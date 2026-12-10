//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

**
** The settings, read from "etc/plenumHistory.props" of the SkySpark
** install on every run, so a change needs no restart.
**
const class PlenumConfig
{
  ** Name and version this sender gives itself in every call.
  static const Str sender := "plenumHistory 0.30.1"

  ** Plenum's address, such as https://plenum.example.org (no trailing slash kept)
  const Str plenumUri

  ** The sync source's token, from Plenum (Data sources, Sync sources)
  const Str plenumToken

  ** Plenum's own certificate (a PEM file), for a Plenum whose HTTPS
  ** certificate is self-signed.  Empty: the server's usual trust is used.
  const Str plenumCertFile

  ** Which records are this project's points
  const Str pointFilter

  ** Tags of a point sent to Plenum as its attributes
  const Str[] attributeTags

  ** How often the point list is sent again, in hours
  const Int pointsEveryHours

  ** Points in one call of the point list (Plenum takes 5,000)
  const Int pointsPerCall

  ** Samples in one call (Plenum takes 50,000)
  const Int samplesPerCall

  ** The analytics store's HTTP address, such as http://clickhouse.example.org:8123
  ** (past data only; empty when past data is not sent from here)
  const Str storeUri

  ** The store's user and password
  const Str storeUser
  const Str storePass

  ** Plenum's database in the store, and its landing table
  const Str storeDatabase
  const Str storeTable

  ** Past data: rows held before they are written, the pause after each
  ** write in milliseconds, and how many points are read at once
  const Int batchRows
  const Int flushPauseMs
  const Int parallelism

  private new make(|This| f) { f(this) }

  **
  ** Read the file.  A SkySpark service runs with its working directory at
  ** <install>/var, a command line at <install>, so three places are tried.
  **
  static PlenumConfig load()
  {
    name := `etc/plenumHistory.props`
    candidates := File[,]
    candidates.add(Env.cur.workDir + name)
    parent := Env.cur.workDir.parent
    if (parent != null) candidates.add(parent + name)
    candidates.add(Env.cur.homeDir + name)

    file := candidates.find |f| { f.exists }
    if (file == null)
    {
      checked := candidates.join(", ") |f| { f.osPath }
      throw Err("plenumHistory: no settings file; looked for $checked")
    }
    p := file.readProps
    return PlenumConfig
    {
      it.plenumUri        = trimSlash(p.get("plenumUri", ""))
      it.plenumToken      = p.get("plenumToken", "").trim
      it.plenumCertFile   = p.get("plenumCertFile", "").trim
      it.pointFilter      = p.get("pointFilter", "point and his").trim
      it.attributeTags    = names(p.get("attributeTags", "navName,tz,bacnetCur,bacnetHis,bacnetConnRef,haystackCur,haystackHis,haystackConnRef"))
      it.pointsEveryHours = p.get("pointsEveryHours", "24").toInt.max(1)
      it.pointsPerCall    = p.get("pointsPerCall", "2000").toInt.max(1).min(5000)
      it.samplesPerCall   = p.get("samplesPerCall", "20000").toInt.max(1).min(50000)
      it.storeUri         = trimSlash(p.get("storeUri", ""))
      it.storeUser        = p.get("storeUser", "default").trim
      it.storePass        = p.get("storePass", "")
      it.storeDatabase    = word(p.get("storeDatabase", "plenum"), "storeDatabase")
      it.storeTable       = word(p.get("storeTable", "history_landing"), "storeTable")
      it.batchRows        = p.get("batchRows", "100000").toInt.max(1)
      it.flushPauseMs     = p.get("flushPauseMs", "0").toInt.max(0)
      it.parallelism      = p.get("parallelism", "1").toInt.max(1)
    }
  }

  ** Throw unless Plenum's address and token are set.
  Void needPlenum()
  {
    if (plenumUri.isEmpty || plenumToken.isEmpty)
      throw Err("plenumHistory: set plenumUri and plenumToken in etc/plenumHistory.props")
  }

  ** Throw unless the store's address is set.
  Void needStore()
  {
    if (storeUri.isEmpty)
      throw Err("plenumHistory: set storeUri (and storeUser, storePass, storeDatabase) in etc/plenumHistory.props")
  }

  private static Str trimSlash(Str s)
  {
    s = s.trim
    while (s.endsWith("/")) s = s[0..-2]
    return s
  }

  private static Str[] names(Str raw)
  {
    out := Str[,]
    raw.split(',').each |Str s| { if (!s.trim.isEmpty) out.add(s.trim) }
    return out.toImmutable
  }

  ** A database or table name goes into the text of a statement, so it is
  ** letters, digits and underscores only.
  private static Str word(Str s, Str key)
  {
    s = s.trim
    if (s.isEmpty || !s.all |Int c->Bool| { c.isAlphaNum || c == '_' })
      throw Err("plenumHistory: $key must be letters, digits and underscores")
    return s
  }
}
