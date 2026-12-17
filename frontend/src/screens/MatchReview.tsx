import { FocusContext, doesFocusableExist, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useCallback, useEffect, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { MatchFinding, MatchReport } from "../api/types";
import { Button } from "../components/Button";
import { useCopy } from "../copy";
import { useInitialFocus } from "../nav/focus";
import { useNav } from "../nav/router";
import { Slide } from "../components/Slide";

const when = (t: number | null) =>
  t ? new Date(t * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }) : "not yet";

/** One movie: what Plex says, what the file says, and the three ways out. */
function Finding({ f, onFix, onDismiss }: { f: MatchFinding; onFix: (f: MatchFinding) => void; onDismiss: (f: MatchFinding) => void }) {
  const nav = useNav();
  const want = f.want && f.want.title ? `${f.want.title}${f.want.year ? ` (${f.want.year})` : ""}` : null;
  return (
    <section className={`finding finding-${f.severity}`}>
      {f.poster ? <img className="finding-poster" src={f.poster} alt="" loading="lazy" /> : <div className="finding-poster" />}
      <div className="finding-text">
        <div className="finding-kicker">{f.severity === "wrong" ? "Looks wrong" : "Worth a look"}</div>
        <h2>{f.title}{f.year ? ` (${f.year})` : ""}</h2>
        <p>{f.reason}</p>
        {f.llm && <p className="finding-llm">Second opinion: {f.llm}</p>}
        <p className="finding-file">{f.folder} / {f.file}</p>
        <div className="actions">
          {want && <Button focusKey={`mf:${f.id}:fix`} primary icon="match" onPress={() => onFix(f)}>{`Fix to ${want}`}</Button>}
          <Button focusKey={`mf:${f.id}:pick`} icon="search"
            onPress={() => nav.push({ name: "match", id: f.id, title: f.name || f.title, year: f.file_year ?? f.year })}>Fix match…</Button>
          <Button focusKey={`mf:${f.id}:ok`} icon="check" onPress={() => onDismiss(f)}>It's fine</Button>
        </div>
      </div>
    </section>
  );
}

/**
 * Match check's findings (Settings → Match check): movies Plex may have matched to the wrong film.
 * Report-only unless "Fix clear cases" is on; every fix here is James's press.
 */
export function MatchReview({ toast }: { toast: (m: string) => void }) {
  const copy = useCopy();
  const [r, setR] = useState<MatchReport | null>(null);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "matchreview", trackChildren: true });
  const load = useCallback(() => api.matchReport().then(setR, () => toast(copy("error"))), [toast, copy]);
  useEffect(() => {
    void load();
  }, [load]);
  useDaemonEvents((e) => {
    if (e.type === "matchcheck") {
      void load();
      toast(`Match check: ${e.wrong} look wrong, ${e.doubtful} worth a look${e.fixed ? `, ${e.fixed} fixed` : ""}.`);
    }
  });
  const first = r?.findings[0];
  useInitialFocus(r !== null, () => (first ? (doesFocusableExist(`mf:${first.id}:fix`) ? `mf:${first.id}:fix` : `mf:${first.id}:pick`) : "mc:run"));

  // after a row goes, on to the next one (or the one before, at the end of the list)
  const drop = (f: MatchFinding) => {
    const list = r?.findings ?? [];
    const i = list.findIndex((x) => x.id === f.id);
    const next = list[i + 1] ?? list[i - 1];
    if (next) setFocus(doesFocusableExist(`mf:${next.id}:fix`) ? `mf:${next.id}:fix` : `mf:${next.id}:pick`);
    else setFocus("mc:run");
    setR((x) => x && { ...x, findings: x.findings.filter((y) => y.id !== f.id) });
  };
  const fix = async (f: MatchFinding) => {
    toast(`Fixing ${f.title}…`);
    try {
      await api.fixFinding(f.id);
      toast(`${f.title} is now ${f.want?.title ?? "fixed"}.`);
      drop(f);
    } catch {
      toast("Plex didn't take that. Try Fix match….");
    }
  };
  const dismiss = async (f: MatchFinding) => {
    await api.dismissFinding(f.id).catch(() => undefined);
    drop(f);
  };
  const run = async () => {
    await api.runMatchCheck(true).catch(() => undefined);
    setR((x) => x && { ...x, running: true });
    toast("Checking every movie. A minute or so.");
  };
  const autofix = async () => {
    if (!r) return;
    setR(await api.setMatchAutofix(!r.autofix));
  };

  const wrong = r?.findings.filter((f) => f.severity === "wrong").length ?? 0;
  const doubtful = (r?.findings.length ?? 0) - wrong;
  return (
    <FocusContext.Provider value={focusKey}>
      <div className="settings">
        <Slide ref={ref} className="settings-body" axis="y">
          <h1>Match check</h1>
          <section className="setting">
            <div className="setting-text">
              <h2>{r === null ? copy("loading") : r.findings.length ? `${wrong} look wrong · ${doubtful} worth a look` : "Every match looks right."}</h2>
              <p>
                {r && `Last checked ${when(r.ran_at)}${r.checked ? ` (${r.checked.toLocaleString()} movies)` : ""}. `}
                Compares each movie Plex matched with what Radarr downloaded and what its folder says; the local LLM weighs in on names that don't fit.
                {r?.running && <strong> Checking now…</strong>}
              </p>
            </div>
            <div className="setting-actions">
              <Button focusKey="mc:run" icon="restart" onPress={() => void run()}>Check all again</Button>
              <Button focusKey="mc:auto" icon={r?.autofix ? "on" : "off"} onPress={() => void autofix()}>
                {r?.autofix ? "Fixes clear cases itself" : "Reports only"}
              </Button>
            </div>
          </section>
          {r?.fixed.length ? (
            <p className="finding-fixed">Fixed on its own: {r.fixed.slice(0, 6).map((x) => `${x.title} → ${x.to.title}`).join(" · ")}</p>
          ) : null}
          {r?.findings.map((f) => <Finding key={f.id} f={f} onFix={(x) => void fix(x)} onDismiss={(x) => void dismiss(x)} />)}
        </Slide>
      </div>
    </FocusContext.Provider>
  );
}
