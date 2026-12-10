//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using web
using hx
using util
using inet
using crypto

**
** The two connections: to Plenum (the point list, what is wanted, new
** samples) and to the analytics store (past data, to the landing table).
**
const class PlenumHttp
{
  **
  ** One call to Plenum's sync routes with the source's token.  `body` is
  ** sent as JSON; with none the call is a GET.  Returns the answer.
  ** Throws Err with Plenum's own words on anything but 200.
  **
  static Str:Obj? plenum(PlenumConfig cfg, Str path, Obj? body := null)
  {
    cfg.needPlenum
    c := WebClient(Uri.fromStr(cfg.plenumUri + path))
    c.reqHeaders["Authorization"] = "Bearer " + cfg.plenumToken
    // Which project this runs in.  A sync source in Plenum can be for one
    // project; Plenum then refuses every other (409, with its reason).
    proj := project
    if (!proj.isEmpty) c.reqHeaders["X-Plenum-Sync-Scope"] = proj
    if (!cfg.plenumCertFile.isEmpty) c.socketConfig = trusting(cfg.plenumCertFile)
    Int code := 0
    Str text := ""
    try
    {
      if (body == null)
      {
        c.reqMethod = "GET"
        c.writeReq
        c.readRes
      }
      else
      {
        c.reqHeaders["Content-Type"] = "application/json"
        c.postStr(JsonOutStream.writeJsonToStr(body))
      }
      code = c.resCode
      text = c.resStr
    }
    catch (Err e)
    {
      what := e.toStr
      if (what.contains("SSLHandshake") || what.contains("PKIX") || what.contains("certificate"))
        throw Err("this server does not trust Plenum's HTTPS certificate. Save Plenum's certificate " +
                  "(Settings, Download certificate) on this server and name the file in plenumCertFile. [$what]")
      throw e
    }
    finally { c.close }
    if (code == 403)
      throw Err("Plenum refused the token (403): is plenumToken a sync source's, and current?")
    if (code == 409)
      throw Err("Plenum refused this project (409): " + clip(text))
    if (code != 200)
      throw Err("Plenum answered $code to $path: " + clip(text))
    return (Str:Obj?)JsonInStream(text.in).readJson
  }

  **
  ** One statement to the store, in the body (never in the address, where
  ** it would be re-encoded).  Returns the answer's text.
  **
  static Str store(PlenumConfig cfg, Str statement)
  {
    cfg.needStore
    c := WebClient(Uri.fromStr(cfg.storeUri + "/"))
    c.reqHeaders["X-ClickHouse-User"] = cfg.storeUser
    c.reqHeaders["X-ClickHouse-Key"]  = cfg.storePass
    Int code := 0
    Str text := ""
    try
    {
      c.postStr(statement)
      code = c.resCode
      text = c.resStr
    }
    finally { c.close }
    if (code != 200) throw Err("the store answered $code: " + clip(text))
    return text
  }

  **
  ** Socket settings that trust the certificates in a PEM file, and only
  ** those, for the connection to Plenum.
  **
  private static SocketConfig trusting(Str path)
  {
    file := File.os(path)
    if (!file.exists) throw Err("plenumHistory: plenumCertFile not found: $path")
    store := Crypto.cur.loadKeyStore(null)
    certs := Crypto.cur.loadX509(file.in)
    if (certs.isEmpty) throw Err("plenumHistory: no certificate in $path")
    certs.each |Cert cert, Int i| { store.setTrust("plenum$i", cert) }
    return SocketConfig.cur.copy { it.truststore = store }
  }

  ** The name of the project the calling function runs in; "" outside one.
  static Str project()
  {
    cx := HxContext.curHx(false)
    return cx == null ? "" : cx.rt.name
  }

  private static Str clip(Str s) { s.size > 300 ? s[0..<300] : s }
}
