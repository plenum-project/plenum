//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using haystack
using hx

**
** New data: ask Plenum which points a person bound and how far each has
** been received, and send what is newer.  Plenum holds the marks, so
** nothing is kept here: a run that fails part way is simply picked up by
** the next one from what Plenum confirmed.
**
class PlenumSync
{
  ** One run.  Returns one line saying what happened.
  static Str run(HxContext cx, PlenumConfig cfg)
  {
    return PlenumSync(cx, cfg).doRun
  }

  ** How long Plenum said to wait before the next run, in seconds (the
  ** answer of the last run of this object).
  Int intervalS := 900

  private HxContext cx
  private PlenumConfig cfg

  private Obj?[] batch := Obj?[,]   // the points of the next call
  private Int held     := 0         // samples in batch

  private Int bound    := 0
  private Int pointsOk := 0
  private Int gone     := 0
  private Int read     := 0
  private Int accepted := 0
  private Int refused  := 0
  private Int skipped  := 0
  private Int tooOld   := 0
  private Int calls    := 0
  private Str[] errors := Str[,]
  private Bool sendFailed := false

  ** A person asked Plenum for the point list (Learn) since the last one.
  Bool pointsAsked := false

  ** A person asked Plenum for past data and a month of it waits.
  Bool pastAsked := false

  new make(HxContext cx, PlenumConfig cfg)
  {
    this.cx  = cx
    this.cfg = cfg
  }

  Str doRun()
  {
    t0 := Duration.now
    try
    {
      want := PlenumHttp.plenum(cfg, "/api/sync/wanted")
      every := want["interval_s"] as Num
      if (every != null) intervalS = every.toInt.max(60)
      pointsAsked = want["send_points"] == true
      pastAsked   = want["past"] != null
      keepFrom := DateTime.fromIso((Str)want["keep_from"]).toUtc
      // Never past this run's start: a sample stamped ahead of the clock
      // would move Plenum's mark ahead and hide what comes before it.
      runStart := DateTime.nowUtc
      points := (Obj?[])(want["points"] ?: Obj?[,])
      bound = points.size
      points.each |Obj? o|
      {
        p := (Str:Obj?)o
        try
        {
          one(p, keepFrom, runStart)
          pointsOk++
        }
        catch (Err e)
        {
          // A failed send stops the run; a point that cannot be read does not.
          if (sendFailed) throw e
          pid := p["id"]
          errors.add("$pid: ${e.msg}")
        }
      }
      flush
    }
    catch (Err e)
    {
      if (errors.isEmpty || sendFailed) errors.add(e.msg)
    }
    ms := (Duration.now - t0).toMillis
    errPart := errors.isEmpty ? "" : " errs=[" + errors[0..<errors.size.min(3)].join("; ") + "]"
    return "bound=$bound ok=$pointsOk notHere=$gone read=$read accepted=$accepted refused=$refused " +
           "skipped=$skipped olderThanPlenumKeeps=$tooOld calls=$calls elapsedMs=$ms$errPart"
  }

  ** Read one bound point from its mark forward and queue its samples.
  private Void one(Str:Obj? p, DateTime keepFrom, DateTime runStart)
  {
    idStr := (Str)p["id"]
    group := (p["group"] as Str) ?: ""
    id := Ref.fromStr(idStr, false)
    if (id == null || cx.db.readById(id, false) == null) { gone++; return }

    markStr := p["received_through"] as Str
    mark    := markStr == null ? null : DateTime.fromIso(markStr).toUtc
    start   := (mark != null && mark > keepFrom) ? mark : keepFrom
    if (start >= runStart) return
    markMs  := mark == null ? Int.minVal : mark.toJava
    keepMs  := keepFrom.toJava
    endMs   := runStart.toJava

    samples := Obj?[,]
    // The historian also hands back the items next to the span's ends, so
    // each one is checked against the mark and the run's start here.
    cx.db.his.read(id, Span.makeAbs(start, runStart), null) |item|
    {
      ms := item.ts.toJava
      if (ms <= markMs || ms > endMs) return
      if (ms < keepMs) { tooOld++; return }
      v := valueOf(item.val)
      if (v == null) { skipped++; return }
      samples.add(Obj?[ms, v])
      read++
      if (held + samples.size >= cfg.samplesPerCall)
      {
        queue(group, idStr, samples)
        samples = Obj?[,]
        flush
      }
    }
    queue(group, idStr, samples)
  }

  private Void queue(Str group, Str id, Obj?[] samples)
  {
    if (samples.isEmpty) return
    batch.add(Str:Obj?["group": group, "id": id, "samples": samples])
    held += samples.size
  }

  ** Send what is queued.  Plenum moves its marks as it takes the samples.
  private Void flush()
  {
    if (batch.isEmpty) return
    try
    {
      got := PlenumHttp.plenum(cfg, "/api/sync/samples",
               Str:Obj?["sender": PlenumConfig.sender, "points": batch])
      calls++
      took := count(got, "accepted")
      accepted += took
      refused  += held - took
    }
    catch (Err e)
    {
      sendFailed = true
      throw e
    }
    batch = Obj?[,]
    held  = 0
  }

  **
  ** A historian value as Plenum takes one: a number, true or false, or a
  ** short text.  Null for anything else (NA, null, not finite).
  **
  static Obj? valueOf(Obj? val)
  {
    if (val is Number)
    {
      f := ((Number)val).toFloat
      if (f.isNaN || f == Float.posInf || f == Float.negInf) return null
      return f
    }
    if (val is Bool) return val
    if (val is Str)
    {
      s := (Str)val
      return s.isEmpty || s.size > 200 ? null : s
    }
    return null
  }

  private static Int count(Str:Obj? got, Str key)
  {
    n := got[key] as Num
    return n == null ? 0 : n.toInt
  }
}
