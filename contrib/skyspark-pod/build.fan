#! /usr/bin/env fan
//
// Copyright (c) 2026, the Plenum authors
// Licensed under the Apache License, Version 2.0
//

using build

**
** Build: plenumHistory
**
** Compile with Fantom 1.0.82 against a SkySpark 3.1 install (see README.md):
**
**   export FAN_ENV=util::PathEnv
**   export FAN_ENV_PATH=/path/to/skyspark
**   fan build.fan
**
class Build : BuildPod
{
  new make()
  {
    podName = "plenumHistory"
    summary = "Sends a SkySpark project's points and history to Plenum"
    version = Version("0.30.2")
    meta    = ["org.name":     "Plenum",
               "org.uri":      "https://github.com/plenum-project/plenum",
               "proj.name":    "Plenum",
               "proj.uri":     "https://github.com/plenum-project/plenum",
               "license.name": "Apache-2.0",
               "vcs.name":     "Git",
               "vcs.uri":      "https://github.com/plenum-project/plenum",
              ]
    depends = [
      "sys 1.0",
      "concurrent 1.0",
      "inet 1.0",
      "web 1.0",
      "util 1.0",
      "crypto 1.0",
      "haystack 3.1",
      "axon 3.1",
      "folio 3.1",
      "hx 3.1"
    ]
    srcDirs = [`fan/`]
    resDirs = [`lib/`]
    index   = ["ph.lib": "plenumHistory"]
  }
}
