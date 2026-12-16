//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using haystack
using hx
using axon
using concurrent

**
** The Axon functions.  All are an admin's.
**
const class PlenumHistoryFuncs
{
  // When the next scheduled run is due and when the point list was last
  // sent, in milliseconds since 1970.  Kept only in memory: after a
  // restart the first run is due at once and sends the point list.
  private static const AtomicInt nextRunMs  := AtomicInt(0)
  private static const AtomicInt pointsAtMs := AtomicInt(0)
  private static const AtomicBool running   := AtomicBool(false)

  **
  ** Check the settings and both connections without sending anything:
  ** asks Plenum what it wants, and the store for the landing table.
  **
  @Axon { admin = true }
  static Str plenumHistoryPing()
  {
    cfg := PlenumConfig.load
    out := StrBuf()
    try
    {
      want := PlenumHttp.plenum(cfg, "/api/sync/wanted")
      pts  := (want["points"] as List)?.size ?: 0
      source := want["source"]
      every  := want["interval_s"]
      scope  := want["scope"] as Str
      here   := PlenumHttp.project
      forPart := scope == null ? "any project (this one is '$here')" : "project '$scope'"
      out.add("Plenum: ok, source '$source' for $forPart, $pts points bound, every $every s")
    }
    catch (Err e) { out.add("Plenum: ${e.msg}") }
    out.add("; ")
    if (cfg.storeUri.isEmpty) out.add("store: not set (needed only for past data)")
    else
    {
      try
      {
        n := PlenumHttp.store(cfg, "SELECT count() FROM ${cfg.storeDatabase}.${cfg.storeTable}").trim
        out.add("store: ok, $n rows in ${cfg.storeTable}")
      }
      catch (Err e) { out.add("store: ${e.msg}") }
    }
    return out.toStr
  }

  **
  ** Send this project's point list to Plenum now.  The points then show
  ** in Plenum under the sync source, grouped by site, ready to bind.
  **
  @Axon { admin = true }
  static Str plenumHistoryPoints()
  {
    cx  := HxContext.curHx
    cfg := PlenumConfig.load
    res := PlenumPoints.send(cx, cfg)
    pointsAtMs.val = DateTime.nowUtc.toJava
    return res
  }

  **
  ** Send new samples of the points a person bound in Plenum.  This is the
  ** function a task runs on a schedule:
  **
  **   plenumHistorySync()
  **
  ** Plenum sets the pace: a run that comes before the interval Plenum
  ** gave has passed does nothing, so the task can simply run every few
  ** minutes.  Pass true to run now whatever the pace.  The point list is
  ** sent again once a day (pointsEveryHours).
  **
  ** The same schedule also carries past data a person asked for in Plenum
  ** (Bring in past data): each run sends one month of it, newest first,
  ** to the landing table, until the request is done.  That needs the
  ** store settings (storeUri and the rest).
  **
  @Axon { admin = true }
  static Str plenumHistorySync(Bool now := false)
  {
    cx  := HxContext.curHx
    cfg := PlenumConfig.load
    nowMs := DateTime.nowUtc.toJava
    if (!now && nowMs < nextRunMs.val)
    {
      // Not time to send samples, but a person may have asked Plenum for
      // the point list (Learn) or for past data: one light call finds out.
      left := (nextRunMs.val - nowMs) / 1000
      notDue := "not due: next run in $left s (plenumHistorySync(true) runs now)"
      asked := false
      past  := false
      try
      {
        want := PlenumHttp.plenum(cfg, "/api/sync/wanted")
        asked = want["send_points"] == true
        past  = want["past"] != null
      }
      catch (Err e) { return notDue + "; Plenum: ${e.msg}" }
      if (!asked && !past) return notDue
      if (!running.compareAndSet(false, true)) return "a run is still going"
      try
      {
        out := notDue
        if (asked)
        {
          res := PlenumPoints.send(cx, cfg)
          pointsAtMs.val = nowMs
          out = "pointList (asked for in Plenum): " + res + "; " + out
        }
        if (past) out = pastPart(cx, cfg) + out
        return out
      }
      finally { running.val = false }
    }
    if (!running.compareAndSet(false, true))
      return "a run is still going"
    try
    {
      pointsPart := ""
      sentList := false
      if (nowMs - pointsAtMs.val >= cfg.pointsEveryHours * 3_600_000)
      {
        pointsPart = "pointList: " + PlenumPoints.send(cx, cfg) + "; "
        pointsAtMs.val = nowMs
        sentList = true
      }
      sync := PlenumSync(cx, cfg)
      res  := sync.doRun
      if (sync.pointsAsked && !sentList)
      {
        pointsPart = "pointList (asked for in Plenum): " + PlenumPoints.send(cx, cfg) + "; "
        pointsAtMs.val = nowMs
      }
      // A little early, so a task on the same interval does not skip a turn.
      nextRunMs.val = nowMs + sync.intervalS * 1000 - 30_000
      // Past data a person asked for in Plenum: one month a run, after the
      // new samples, so the request is worked through between syncs.
      pastLine := sync.pastAsked ? pastPart(cx, cfg) : ""
      return pastLine + pointsPart + res
    }
    finally { running.val = false }
  }

  ** One month of past data that Plenum asked for, as a part of a run's line.
  private static Str pastPart(HxContext cx, PlenumConfig cfg)
  {
    try
    {
      line := PlenumPast.asked(cx, cfg)
      return line.isEmpty ? "" : line + "; "
    }
    catch (Err e) { return "pastData: ${e.msg}; " }
  }

  **
  ** Send past data to Plenum's landing table in the analytics store.
  **
  **   plenumHistoryPast(null, 2024-01-01, 2025-01-01)            every point of pointFilter
  **   plenumHistoryPast(@siteId, 2024-01-01, 2025-01-01)         one site's points
  **   plenumHistoryPast("siteRef->dis == \"East\"", 2024-01-01, 2025-01-01)   a filter
  **   plenumHistoryPast(@pointId, 2024-01-01, 2024-02-01)        one point
  **
  ** `start` and `end` are UTC dates: from the first's midnight up to, not
  ** including, the second's.  Nothing is remembered between runs and the
  ** same span can be sent again: of two rows for one point and time the
  ** store keeps the later.  Plenum then copies the rows to its points
  ** (History import).  Send one site or one year at a time.
  **
  @Axon { admin = true }
  static Str plenumHistoryPast(Obj? points, Date start, Date end)
  {
    cx  := HxContext.curHx
    cfg := PlenumConfig.load
    if (end <= start) throw Err("plenumHistoryPast: end must be after start")
    span := Span.makeAbs(start.midnight(TimeZone.utc), end.midnight(TimeZone.utc))

    base := PlenumPoints.filter(cfg)
    Dict[]? recs
    if (points == null) recs = cx.db.readAllList(base, null)
    else if (points is Str) recs = cx.db.readAllList(base.and(Filter((Str)points)), null)
    else if (points is Ref)
    {
      rec := cx.db.readById((Ref)points)
      if (rec.has("site")) recs = cx.db.readAllList(base.and(Filter.eq("siteRef", rec.id)), null)
      else if (rec.has("equip")) recs = cx.db.readAllList(base.and(Filter.eq("equipRef", rec.id)), null)
      else if (rec.has("hisFunc")) throw Err("plenumHistoryPast: ${rec.dis} stores no history (it has hisFunc)")
      else recs = [rec]
    }
    else throw Err("plenumHistoryPast: points is null, a filter, or the id of a site, an equip or a point")

    ids := Ref[,]
    recs.each |Dict r| { ids.add(r.id) }
    if (ids.isEmpty) return "points=0: nothing matches"
    return PlenumPast.run(cx, cfg, ids, span)
  }
}
