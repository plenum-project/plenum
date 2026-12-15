import { useEffect, useState } from "react";
import { api, type S223Port } from "./api";

// An equipment's inlets and outlets, as a 223 file read in gave them (0.39.0):
// what each is, what flows through it, the duct, pipe or wire it is on and
// what is at the other end. Read-only: they come from the project's model.
// Nothing is shown for an equipment no file described.

const WAY = { in: "Inlet", out: "Outlet", both: "Two-way" } as const;

export default function Connections({ id, stamp, onSelect }: { id: string; stamp: unknown; onSelect: (id: string) => void }) {
  const [points, setPoints] = useState<S223Port[]>([]);
  useEffect(() => {
    let live = true;
    setPoints([]);
    api
      .s223Connections(id)
      .then((r) => live && setPoints(r.points))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [id, stamp]);
  if (points.length === 0) return null;
  return (
    <>
      <h3 data-tip="from the 223 model read into this building (Ontology check). The feeds links below follow from these.">
        Inlets and outlets
      </h3>
      <ul className="links">
        {points.map((p) => (
          <li key={p.id}>
            <span>
              <span className="pill">{WAY[p.direction]}</span> {p.name}{" "}
              {p.medium_label ? <span className="pill">{p.medium_label.toLowerCase()}</span> : null}
              <div className="muted">
                {p.connection ? (
                  <>
                    on {p.connection.name}
                    {p.ends.length ? " to " : ""}
                    {p.ends.map((e, i) => (
                      <span key={i}>
                        {i ? ", " : ""}
                        {e.id ? (
                          <a
                            href="#"
                            onClick={(ev) => {
                              ev.preventDefault();
                              onSelect(e.id!);
                            }}
                          >
                            {e.name}
                          </a>
                        ) : (
                          <>
                            {e.name}
                            {e.kind === "junction" ? " (junction)" : e.kind === "domain_space" ? " (part of a room)" : ""}
                          </>
                        )}
                      </span>
                    ))}
                  </>
                ) : (
                  "not connected to anything in the model"
                )}
              </div>
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}
