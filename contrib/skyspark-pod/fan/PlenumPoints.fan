//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using haystack
using hx

**
** The point list: what this project's points are, as Plenum takes them.
** A point's id is its record id; its group is the name of its site.
**
class PlenumPoints
{
  **
  ** Send the whole list to Plenum, in parts under one run.  Returns one
  ** line saying what was sent and what Plenum made of it.
  **
  static Str send(HxContext cx, PlenumConfig cfg)
  {
    return PlenumPoints(cx, cfg).doSend
  }

  **
  ** Which records are sent: those of `pointFilter` that have stored
  ** history.  A point whose history is worked out when it is read (it
  ** carries `hisFunc`) stores none, so it has nothing to send and is left
  ** out, rather than listed in Plenum as a point that never reports.
  **
  static Filter filter(PlenumConfig cfg)
  {
    Filter(cfg.pointFilter).and(Filter.has("his")).and(Filter.missing("hisFunc"))
  }

  ** The id of a point as it is sent everywhere: to Plenum's point list,
  ** with its samples, and in the landing table.
  static Str idOf(Dict pt) { pt.id.toStr }

  private HxContext cx
  private PlenumConfig cfg
  private Str:Str names := Str:Str[:]  // a referenced record's id -> its name

  private new make(HxContext cx, PlenumConfig cfg)
  {
    this.cx  = cx
    this.cfg = cfg
  }

  private Str doSend()
  {
    pts := cx.db.readAllList(filter(cfg), null)
    run := "run-" + DateTime.nowUnique.toStr
    sent := 0; added := 0; changed := 0; invalid := 0; missing := 0
    units := Str[,]
    part := Obj?[,]
    pts.each |Dict pt, Int i|
    {
      part.add(describe(pt))
      last := i == pts.size - 1
      if (part.size >= cfg.pointsPerCall || last)
      {
        got := PlenumHttp.plenum(cfg, "/api/sync/points",
                 Str:Obj?["sender": PlenumConfig.sender, "run": run, "last": last, "points": part])
        sent    += part.size
        added   += count(got, "added")
        changed += count(got, "changed")
        invalid += count(got, "invalid")
        missing += count(got, "missing")
        more := got["unmapped_units"] as List
        if (more != null) more.each |Obj? u| { if (u != null && !units.contains(u.toStr)) units.add(u.toStr) }
        part = Obj?[,]
      }
    }
    if (pts.isEmpty)
      return "points=0: nothing matches pointFilter '${cfg.pointFilter}', nothing sent"
    unitPart := units.isEmpty ? "" : " unitsPlenumDoesNotKnow=[" + units.join(", ") + "]"
    return "points=$sent added=$added changed=$changed invalid=$invalid noLongerListed=$missing$unitPart"
  }

  ** One point as Plenum's point list takes it.
  private Str:Obj? describe(Dict pt)
  {
    out := Str:Obj?[:]
    out["id"]    = idOf(pt)
    out["name"]  = pt.dis
    out["group"] = nameOf(pt["siteRef"])
    out["kind"]  = kindOf(pt)
    unit := pt["unit"] as Str
    if (unit != null && !unit.isEmpty) out["unit"] = unit
    equip := nameOf(pt["equipRef"])
    if (!equip.isEmpty) out["description"] = equip

    attrs := Str:Obj?[:]
    if (!equip.isEmpty) attrs["equip"] = equip
    cfg.attributeTags.each |Str tag|
    {
      v := pt[tag]
      if (v == null) return
      text := v is Ref ? nameOf(v) : v.toStr
      if (!text.isEmpty && text.size <= 300) attrs[tag] = text
    }
    markers := Str[,]
    pt.each |Obj? v, Str n| { if (v === Marker.val) markers.add(n) }
    if (!markers.isEmpty)
    {
      joined := markers.sort.join(" ")
      if (joined.size <= 1000) attrs["markers"] = joined
    }
    if (!attrs.isEmpty) out["attributes"] = attrs
    return out
  }

  ** Plenum's four kinds of value from the point's kind tag.
  static Str kindOf(Dict pt)
  {
    kind := pt["kind"] as Str
    if (kind == "Bool") return "bool"
    if (kind == "Str")  return pt.has("enum") ? "enum" : "string"
    return "number"
  }

  ** The name of the record a tag refers to, or "" when there is none.
  private Str nameOf(Obj? ref)
  {
    id := ref as Ref
    if (id == null) return ""
    key := id.toStr
    name := names[key]
    if (name == null)
    {
      rec := cx.db.readById(id, false)
      name = rec == null ? "" : rec.dis
      names[key] = name
    }
    return name
  }

  private static Int count(Str:Obj? got, Str key)
  {
    n := got[key] as Num
    return n == null ? 0 : n.toInt
  }
}
