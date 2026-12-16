import { FocusContext, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { api, useDaemonEvents } from "../api/client";
import type { Section, Settings as SettingsT } from "../api/types";
import { Button } from "../components/Button";
import { MainNav } from "../components/MainNav";
import { PLAIN_TAGLINE, pickTagline, useCopy, useTaglines } from "../copy";
import { useInitialFocus } from "../nav/focus";

interface Props {
  sections: Section[];
  settings: SettingsT;
  onChange: (s: SettingsT) => void;
  server: string | null;
  toast: (m: string) => void;
}

const LEARN_SECONDS = 15;

export function Settings({ sections, settings, onChange, server, toast }: Props) {
  const copy = useCopy();
  const taglines = useTaglines();
  const [learnError, setLearnError] = useState<string | null>(null);
  const [left, setLeft] = useState(0);
  const { ref, focusKey } = useFocusable<HTMLDivElement>({ focusKey: "settings", trackChildren: true });
  useInitialFocus(true, "set:taglines");
  const learning = settings.switch.learning;

  useEffect(() => {
    if (!learning) return;
    setLeft(LEARN_SECONDS);
    const t = setInterval(() => setLeft((x) => Math.max(0, x - 1)), 1000);
    return () => clearInterval(t);
  }, [learning]);

  useDaemonEvents((e) => {
    if (e.type !== "switch-learn") return;
    if (e.key !== null) {
      setLearnError(null);
      onChange({ ...settings, switch: { key: e.key, label: e.label, learning: false } });
      toast(`${e.label} now switches between Plex HTPC and MEH.`);
    } else if (e.error === "timeout") {
      setLearnError(null);
      onChange({ ...settings, switch: { ...settings.switch, learning: false } });
      toast("No button pressed. Nothing changed.");
    } else {
      setLearnError(e.error);
    }
  });

  const toggleTaglines = async () => onChange(await api.patchSettings({ taglines: !settings.taglines }));
  const learn = async () => {
    setLearnError(null);
    onChange(learning ? await api.cancelLearn() : await api.learnSwitch());
  };
  const toggleMenu = async () => onChange(await api.patchSettings({ menu: settings.menu === "top" ? "side" : "top" }));
  const clear = async () => onChange(await api.patchSettings({ switch_key: null }));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="settings">
        <MainNav sections={sections} current="settings" />
        <div ref={ref} className="settings-body">
          <h1>Settings</h1>

          <section className="setting">
            <div className="setting-text">
              <h2>Taglines</h2>
              <p>Jokes in the loading screens, empty rows and errors. Off swaps every one for plain wording. Buttons are always plain.</p>
            </div>
            <Button focusKey="set:taglines" icon={settings.taglines ? "on" : "off"} onPress={toggleTaglines} className={`toggle${settings.taglines ? " on" : ""}`}>
              {settings.taglines ? "On" : "Off"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Menu</h2>
              <p>Down the left side, like Plex, or as a bar of tabs across the top.</p>
            </div>
            <Button focusKey="set:menu" icon={settings.menu === "top" ? "tabs" : "menu"} onPress={toggleMenu}>
              {settings.menu === "top" ? "Across the top" : "Left side"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Plex HTPC ⇄ MEH. button</h2>
              <p>
                One remote button flips the TV between Plex HTPC and MEH. while both run. Currently:{" "}
                <strong>{settings.switch.label ?? copy("switchUnset")}</strong>
              </p>
              {learning && <p className="setting-live">Press the button on the remote you want to use… {left}</p>}
              {learnError && <p className="setting-error">{learnError}</p>}
            </div>
            <div className="setting-actions">
              <Button focusKey="set:learn" icon={learning ? "close" : "remote"} onPress={learn}>{learning ? "Cancel" : settings.switch.key ? "Change button" : "Set button"}</Button>
              {settings.switch.key !== null && !learning && <Button focusKey="set:clear" icon="close" onPress={clear}>Clear</Button>}
            </div>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Subtitles</h2>
              <p>On by default for everything, in {settings.subtitle_languages.join(", ").toUpperCase() || "EN"} when the file has it. Change them while playing: Down (or Menu) during a video brings up audio and subtitles.</p>
            </div>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Plex</h2>
              <p>{server ? `Linked to ${server}.` : "Linked."}</p>
            </div>
          </section>

          <section className="about">
            <div className="logo logo-large">MEH.</div>
            <p className="about-tagline">{taglines ? pickTagline() : PLAIN_TAGLINE}</p>
            <p className="muted">{copy("credit")}</p>
          </section>
        </div>
      </div>
    </FocusContext.Provider>
  );
}
