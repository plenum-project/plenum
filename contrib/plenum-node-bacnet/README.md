# plenum-node-bacnet: static routes

VOLTTRON's BACnet driver (`volttron-lib-bacnet-driver` 2.0) talks to devices
through `protocol-proxy-bacnet`, a bacpypes3 process it launches per local
interface. The stock proxy finds BACnet routers only by *local broadcast*
(Who-Is-Router-To-Network), so a device behind a router on another subnet —
every MS/TP device at a site whose routers are not on the node's own subnet —
gets "no response".

`static-routes.patch` (against `protocol-proxy-bacnet 2.0.0rc4`, upstream
`eclipse-volttron/lib-protocol-proxy-bacnet`) adds:

- `BACnet(..., static_routes={network: "router ip"})`, installed into
  bacpypes3's router table at start (`install_static_routes`), so a request to
  `<dnet>:<mac>` is unicast to the router with DNET/DADR set;
- `BACnet.load_static_routes(path)`: the JSON file to read — `path`, else
  `$BACNET_PROXY_STATIC_ROUTES`, else `$VOLTTRON_HOME/bacnet-routes.json`;
- `--static-routes-file` on the proxy's launch options.

The driver passes fixed launch options, so the file/environment path is the
one that needs no driver change. Plenum's `export-config` writes
`bacnet-routes.json` from the routed devices' addresses and `push.sh`
installs it at the default location; restart the driver (and `pkill -f
protocol_proxy`) after a routes change.

Verified 2026-11-07: with `{"1010": "127.0.0.1:47831"}` a
`read_property(Address("1010:3"), …)` arrived at 47831 as a unicast NPDU with
control 0x24, DNET 1010, DADR 03.

**Changed 2026-11-09 (tag `plenum-2.0.0rc4.post2`).** The first version of this
patch entered only the path (network -> router) into bacpypes3's routing
cache. That sends the request, but bacpypes3 checks a routed *reply* against
the router's own set of networks, which was empty: the reply raised
"routing cache: no router ..." inside the library and was dropped, so every
read of a routed device timed out although the device had answered. The
patch now fills both. Verified by replaying a live router's reply: the first
version returns an Abort (timeout), this one the value.

**Changed 2026-11-18 (tag `plenum-2.0.0rc4.post2`).** The proxy reads the
routes file through the `bacnet` module instead of through its own `BACnet`
name, which upstream's tests replace with a stand-in; with the earlier patch
ten of those tests failed. Behaviour is the same. This file is the build's
two source files against stock `2.0.0rc4`, exactly.

**Changed 2026-12-03 (tag `plenum-2.0.0rc4.post3`).** A device whose I-Am
never reaches the node is read all the same. bacpypes3's `BatchRead`, which
the proxy uses for every poll, will not read a device it holds no device
info for: it sends a Who-Is and, with no I-Am back, reports "no response"
for every point without sending one read. A device behind a router on
another subnet often answers a Who-Is with a *broadcast* I-Am, which its
router puts on its own subnet and which never reaches the node, although
the same device answers every unicast read. On the first site with many
routed devices 24 of 42 polled "no response" that way while answering
Plenum's ping. With no I-Am the proxy now reads the device object directly
(object identifier, max APDU, segmentation, vendor), enters that as the
device's info and goes on; the instance comes from the driver's own
directed Who-Is. A device that answers neither is not asked again for five
minutes. Verified on that site: all 42 sampled within two polls. This file
is again the build's two source files against stock `2.0.0rc4`, exactly.

## Fork and pin

1. Fork `eclipse-volttron/lib-protocol-proxy-bacnet` into `plenum-project`.
2. On a branch from the tag matching the installed rc (2.0.0rc4):
   `git apply contrib/plenum-node-bacnet/static-routes.patch`
   (paths are `src/protocol_proxy/protocol/bacnet/…`), commit, tag
   `plenum-2.0.0rc4.post3`. (Done: the build is published at
   `plenum-project/plenum-node-bacnet`, branch `plenum-static-routes`.
   Its `post1` tag is the first version of the patch, which drops the routed
   reply, and through `post2` a device whose I-Am does not reach the node
   polls "no response"; use `post3`.)
3. In the node's venv, replace the PyPI package with the fork:
   `pip install --force-reinstall --no-deps
   "git+https://github.com/plenum-project/plenum-node-bacnet@plenum-2.0.0rc4.post3"`
4. Re-apply when the upstream rc moves; the patch is small and local to
   `bacnet.py` / `bacnet_proxy.py`.

Until the fork exists, the patch can be applied straight into a venv:
`cd $(python -c "import protocol_proxy,os;print(os.path.dirname(os.path.dirname(protocol_proxy.__file__)))") && patch -p2 < static-routes.patch`

A venv that already has the first version of the patch: reinstall the stock
package first (`pip install --force-reinstall --no-deps
protocol-proxy-bacnet==2.0.0rc4`), then apply the patch as above.
