import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { PersonPage } from "../api/types";
import { Grid, gridCardKey } from "../components/Grid";
import { useCopy } from "../copy";
import { useInitialFocus } from "../nav/focus";
import { routeFor, useNav } from "../nav/router";
import { OnYouTube } from "../components/OnYouTube";
import { Slide } from "../components/Slide";

const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { year: "numeric", month: "long", day: "numeric" });

function lifeLine(p: PersonPage): string {
  const parts = [];
  if (p.born) parts.push(`Born ${day(p.born)}${p.birthplace ? ` in ${p.birthplace}` : ""}`);
  if (p.died) parts.push(`Died ${day(p.died)}`);
  return parts.join(" · ");
}

/** A cast member: photo, bio from Plex, and everything of theirs in the library. */
export function Person({ id, name, photo }: { id: string; name: string; photo: string | null }) {
  const nav = useNav();
  const copy = useCopy();
  const [p, setP] = useState<PersonPage | null>(null);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: `person:${id}`, trackChildren: true });

  useEffect(() => {
    api.person(id, name).then(setP, () => setP({ id, name, photo, bio: null, items: [] }));
  }, [id, name, photo]);

  useInitialFocus(!!p?.items.length, gridCardKey(`person-${id}`, 0));
  const pic = p?.photo ?? photo;

  return (
    <FocusContext.Provider value={focusKey}>
      <Slide ref={ref} className="person-page" axis="y">
        <header className="person-head">
          <div className="person-photo person-photo-large">
            {pic ? <img src={pic} alt="" /> : <span>{name.split(/\s+/).map((x) => x[0]).slice(0, 2).join("")}</span>}
          </div>
          <div>
            <h1>{p?.name || name}</h1>
            {p && lifeLine(p) && <p className="person-life">{lifeLine(p)}</p>}
            <p className="person-bio">{p ? p.bio ?? copy("noBio") : copy("loading")}</p>
          </div>
        </header>
        {p && (
          <section className="person-library">
            <h2>In your library</h2>
            {p.items.length === 0 ? (
              <p className="row-empty">{copy("personEmpty")}</p>
            ) : (
              <Grid gridKey={`person-${id}`} items={p.items} columns={8} onPress={(it) => nav.push(routeFor(it))} />
            )}
          </section>
        )}
        {p && <div className="person-youtube"><OnYouTube rowKey={`yt-person-${id}`} query={{ person: p.name || name }} title="Interviews on YouTube" /></div>}
      </Slide>
    </FocusContext.Provider>
  );
}
