//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using haystack
using hx
using concurrent
using util

**
** What one reader of past data did.  Const, so it can come back from a
** worker.
**
const class PlenumTally
{
  const Int points
  const Int ok
  const Int rows
  const Int skipped
  const Int writes
  const Str[] errors

  new make(Int points, Int ok, Int rows, Int skipped, Int writes, Str[] errors)
  {
    this.points  = points
    this.ok      = ok
    this.rows    = rows
    this.skipped = skipped
    this.writes  = writes
    this.errors  = errors.toImmutable
  }

  @Operator PlenumTally plus(PlenumTally b)
  {
    PlenumTally(points + b.points, ok + b.ok, rows + b.rows, skipped + b.skipped,
                writes + b.writes, errors.dup.addAll(b.errors))
  }
}

**
** Past data: read points' history over a fixed span and write it to
** Plenum's landing table in the analytics store, as an id, a time and a
** value.  Years of history do not go through Plenum's web service.
** Plenum copies the rows to the points that claim those ids (History
** import), and of two rows for one id and time keeps the later, so the
** same span can be sent again without harm.
**
class PlenumPast
{
  **
  ** Send the history of `ids` between `span`'s ends.  With
  ** `cfg.parallelism` above 1 the points are split among that many
  ** readers.  Returns one line saying what happened.
  **
  static Str run(HxContext cx, PlenumConfig cfg, Ref[] ids, Span span)
  {
    cfg.needStore
    t0 := Duration.now
    n := cfg.parallelism.min(ids.size)
    total := PlenumTally(0, 0, 0, 0, 0, Str[,])
    if (n <= 1)
    {
      total = PlenumPast(cx, cfg, ids, span).doRun
    }
    else
    {
      // A context cannot cross to another thread: each reader makes its
      // own from the runtime and the user's name.
      pool := ActorPool()
      rt   := cx.rt
      user := cx.user.username
      each := (ids.size + n - 1) / n
      futures := Future[,]
      (0..<n).each |Int w|
      {
        from := w * each
        if (from >= ids.size) return
        slice := ids[from..<(from + each).min(ids.size)]
        a := Actor(pool) |Obj? msg->Obj?|
        {
          args := (Obj?[])msg
          wrt  := (HxRuntime)args[0]
          wcx  := wrt.context.create(wrt.user.read((Str)args[1]))
          return PlenumPast(wcx, (PlenumConfig)args[2], (Ref[])args[3], (Span)args[4]).doRun
        }
        Obj?[] packet := [rt, user, cfg, slice.toImmutable, span]
        futures.add(a.send(packet.toImmutable))
      }
      futures.each |Future f|
      {
        try { total = total + (PlenumTally)f.get }
        catch (Err e) { total = total + PlenumTally(0, 0, 0, 0, 0, ["reader: ${e.msg}"]) }
      }
      pool.stop
    }
    ms := (Duration.now - t0).toMillis
    errPart := total.errors.isEmpty ? "" :
               " errs=[" + total.errors[0..<total.errors.size.min(3)].join("; ") + "]"
    return "points=${total.points} ok=${total.ok} err=${total.points - total.ok} written=${total.rows} " +
           "skipped=${total.skipped} writes=${total.writes} readers=${n.max(1)} elapsedMs=$ms$errPart"
  }

  private HxContext cx
  private PlenumConfig cfg
  private Ref[] ids
  private Span span

  // The landing table is kept by month, and the store refuses a write
  // that spans many months, so rows are held by month and written a
  // month at a time.
  private Str:StrBuf months := Str:StrBuf[:]
  private Int held := 0

  private Int ok      := 0
  private Int rows    := 0
  private Int skipped := 0
  private Int writes  := 0
  private Str[] errors := Str[,]
  private Bool writeFailed := false

  private new make(HxContext cx, PlenumConfig cfg, Ref[] ids, Span span)
  {
    this.cx   = cx
    this.cfg  = cfg
    this.ids  = ids
    this.span = span
  }

  private PlenumTally doRun()
  {
    startMs := span.start.toJava
    endMs   := span.end.toJava
    tail    := ",\"sender\":" + JsonOutStream.writeJsonToStr(PlenumConfig.sender) + "}\n"
    try
    {
      ids.each |Ref id|
      {
        try
        {
          pt := cx.db.readById(id)
          head := "{\"source_id\":" + JsonOutStream.writeJsonToStr(PlenumPoints.idOf(pt)) + ",\"ts\":\""
          unit := pt["unit"] as Str
          unitPart := unit == null || unit.isEmpty ? "" : ",\"unit\":" + JsonOutStream.writeJsonToStr(unit)
          cx.db.his.read(id, span, null) |item|
          {
            // The historian also hands back the items next to the span's ends.
            ms := item.ts.toJava
            if (ms < startMs || ms >= endMs) return
            v := PlenumSync.valueOf(item.val)
            if (v == null) { skipped++; return }
            utc := item.ts.toUtc
            month := utc.toLocale("YYYYMM")
            buf := months[month]
            if (buf == null) { buf = StrBuf(); months[month] = buf }
            buf.add(head).add(utc.toLocale("YYYY-MM-DD hh:mm:ss.fff")).add("\"")
            if (v is Float)     buf.add(",\"val_num\":").add(v.toStr).add(unitPart)
            else if (v is Bool) buf.add(",\"val_bool\":").add(v.toStr)
            else                buf.add(",\"val_str\":").add(JsonOutStream.writeJsonToStr(v))
            buf.add(tail)
            held++
            if (held >= cfg.batchRows) write
          }
          ok++
        }
        catch (Err e)
        {
          // A failed write stops the run; a point that cannot be read does not.
          if (writeFailed) throw e
          errors.add("$id: ${e.msg}")
        }
      }
      write
    }
    catch (Err e)
    {
      errors.add("write: ${e.msg}")
    }
    return PlenumTally(ids.size, ok, rows, skipped, writes, errors)
  }

  private Void write()
  {
    if (held == 0) return
    try
    {
      months.each |StrBuf buf, Str month|
      {
        PlenumHttp.store(cfg,
          "INSERT INTO ${cfg.storeDatabase}.${cfg.storeTable} FORMAT JSONEachRow\n" + buf.toStr)
        writes++
      }
    }
    catch (Err e)
    {
      writeFailed = true
      throw e
    }
    rows  += held
    held   = 0
    months = Str:StrBuf[:]
    if (cfg.flushPauseMs > 0) Actor.sleep(Duration(cfg.flushPauseMs * 1_000_000))
  }
}
