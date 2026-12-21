import { FocusContext, setFocus, useFocusable } from "@noriginmedia/norigin-spatial-navigation";
import { useEffect, useState } from "react";
import { ApiError, api, useDaemonEvents } from "../api/client";
import type { Channels, HeldPace, NightDim, Passthrough, ReclinarrKindSettings, ReclinarrSettings, Section, Settings as SettingsT, TvMonitor, SponsorBlock, YouTubeStatus, MatchReport, VoiceStatus, Health, PictureChange, TvPicture } from "../api/types";
import { PhoneCode, shortUrl } from "../components/PhoneCode";
import { SendSetting } from "../components/Send";
import { Button } from "../components/Button";
import { Picker } from "../components/Picker";
import { MainNav } from "../components/MainNav";
import { startScreensaver } from "../components/Screensaver";
import { PLAIN_TAGLINE, pickTagline, useCopy, useTaglines } from "../copy";
import { useInitialFocus } from "../nav/focus";
import { useNav } from "../nav/router";
import { Slide } from "../components/Slide";

interface Props {
  sections: Section[];
  settings: SettingsT;
  onChange: (s: SettingsT) => void;
  server: string | null;
  toast: (m: string) => void;
}

const LEARN_SECONDS = 15;

const PASS: Record<Passthrough, string> = { off: "Off", dd: "Dolby Digital", ddp: "Dolby Digital Plus" };
const CHANNELS: Record<Channels, string> = { auto: "Automatic", stereo: "Stereo", "5.1": "5.1", "7.1": "7.1" };
const SPONSOR: Record<SponsorBlock, string> = { off: "Off", button: "Skip button", auto: "Skip automatically" };
const HELD: Record<HeldPace, string> = { steady: "Steady", slow: "Slow", quick: "Quick", speedup: "Speeds up" };
const TV_MONITOR: Record<TvMonitor, string> = { all: "Everything", latest: "Latest season", future: "Just new episodes" };
const next = <T,>(xs: T[], cur: T): T => xs[(xs.indexOf(cur) + 1) % xs.length];
const SAVER_WAITS = [2, 5, 10, 15, 30];
const SLEEPS = [0, 30, 60, 120];
const sleepLabel = (m: number) => (m === 0 ? "Off" : m < 60 ? `${m} min` : m === 60 ? "1 hr" : `${m / 60} hr`);
const DIM: Record<NightDim, string> = { off: "Off", "22:00": "10 PM", "23:00": "11 PM", "00:00": "Midnight", "01:00": "1 AM" };
const short = (path: string | null) => (path ? path.replace(/\/+$/, "").split("/").slice(-3).join("/") : "—");
const tb = (bytes: number | null | undefined) =>
  bytes == null ? "" : bytes >= 1e12 ? `${(bytes / 1e12).toFixed(1)} TB free` : `${Math.round(bytes / 1e9)} GB free`;

type Kind = "movie" | "show";
/** A Quality or Folder press goes to the next choice, Automatic first: pinned only on purpose. */
const nextProfile = (k: ReclinarrKindSettings): number | null => {
  const ids: (number | null)[] = [null, ...k.profiles.map((p) => p.id)];
  return next(ids, k.pinned_profile ? k.profile : null);
};
const nextRoot = (k: ReclinarrKindSettings): string | null => {
  const paths: (string | null)[] = [null, ...k.roots.map((r) => r.path)];
  return next(paths, k.pinned_root ? k.root : null);
};
// a Radarr/Sonarr profile as named there, its <= and >= read as ≤ and ≥ ("4K (≤10GB)")
const profileName = (k: ReclinarrKindSettings) =>
  (k.profiles.find((p) => p.id === k.profile)?.name ?? "—").replace(/<=/g, "≤").replace(/>=/g, "≥");
const rootLine = (k: ReclinarrKindSettings) => {
  const free = tb(k.roots.find((r) => r.path === k.root)?.free_bytes);
  return `${short(k.root)}${free ? ` (${free})` : ""}`;
};
const auto = (pinned: boolean | undefined) => (pinned === false ? " (automatic)" : "");
/** Quality · folder, with "(automatic)" once when MEH. picked both, not after each. */
const choiceLine = (k: ReclinarrKindSettings) =>
  k.pinned_profile === false && k.pinned_root === false
    ? `${profileName(k)} · ${rootLine(k)} (both automatic)`
    : `${profileName(k)}${auto(k.pinned_profile)} · ${rootLine(k)}${auto(k.pinned_root)}`;
const cycle = <K extends string>(opts: Record<K, string>, cur: K): K => {
  const ks = Object.keys(opts) as K[];
  return ks[(ks.indexOf(cur) + 1) % ks.length];
};

const presetLine = (p?: { backlight?: number; brightness?: number }) =>
  !p ? "not set" : [p.backlight !== undefined && `backlight ${p.backlight}`, p.brightness !== undefined && `brightness ${p.brightness}`].filter(Boolean).join(", ");
const picLine = (p: TvPicture) =>
  p.values.backlight === undefined && p.values.brightness === undefined ? "" : `Backlight ${p.values.backlight ?? "?"} · Brightness ${p.values.brightness ?? "?"}`;

const PART: Record<string, string> = { plex: "Plex", radarr: "Radarr", sonarr: "Sonarr", speech_to_text: "Speech to text", llm: "Local LLM", tv: "TV" };
const uptime = (s: number) => (s >= 86400 ? `${Math.floor(s / 86400)} d` : s >= 3600 ? `${Math.floor(s / 3600)} h` : `${Math.max(1, Math.floor(s / 60))} min`);

export function Settings({ sections, settings, onChange, server, toast }: Props) {
  const copy = useCopy();
  const taglines = useTaglines();
  const [learnError, setLearnError] = useState<string | null>(null);
  const [left, setLeft] = useState(0);
  const [rec, setRec] = useState<ReclinarrSettings | null>(null);
  useEffect(() => {
    api.reclinarr().then(setRec, () => setRec({ enabled: false, tv_monitor: "all" }));
  }, []);
  const patchRec = async (p: Parameters<typeof api.patchReclinarr>[0]) => {
    const r = await api.patchReclinarr(p);
    setRec(r);
    return r;
  };
  // say what changed: a folder press moves where every Get It lands (2026-12-16, one press sent
  // Spaceballs to the small drive)
  const pickRoot = async (kind: Kind) => {
    const k = rec?.[kind];
    if (!k) return;
    const r = (await patchRec({ [`${kind}_root`]: nextRoot(k) }))[kind];
    if (r) toast(`${kind === "movie" ? "Movies" : "Shows"} now go to ${rootLine(r)}${auto(r.pinned_root)}.`);
  };
  const pickProfile = async (kind: Kind) => {
    const k = rec?.[kind];
    if (!k) return;
    const r = (await patchRec({ [`${kind}_profile`]: nextProfile(k) }))[kind];
    if (r) toast(`${kind === "movie" ? "Movies" : "Shows"}: ${profileName(r)}${auto(r.pinned_profile)}.`);
  };
  const nav = useNav();
  const [health, setHealth] = useState<Health | null>(null);
  const [rebootAsk, setRebootAsk] = useState(false);
  // Games: turning it on where Steam isn't installed asks first (James: "First enable prompts for install approval")
  const [installAsk, setInstallAsk] = useState(false);
  const games = settings.games ?? { enabled: false, installed: false, installing: null };
  const pad = settings.pad ?? { enabled: false, connected: [] };
  const togglePad = async () => onChange(await api.patchSettings({ pad_remote: !pad.enabled }));
  const spoken = settings.spoken_replies ?? { enabled: false, available: false };
  const toggleSpoken = async () => onChange(await api.patchSettings({ spoken_replies: !spoken.enabled }));
  const toggleGames = async () => {
    if (games.installing) return;
    if (!games.enabled && !games.installed) setInstallAsk(true);
    else onChange(await api.patchSettings({ games: !games.enabled }));
  };
  useEffect(() => {
    api.health().then(setHealth, () => undefined);
  }, []);
  const [pic, setPic] = useState<TvPicture | null>(null);
  const [picBusy, setPicBusy] = useState(false);
  useEffect(() => {
    api.tvPicture().then(setPic, () => undefined);
  }, []);
  const changePicture = async (c: PictureChange, done: string) => {
    if (picBusy) return;
    setPicBusy(true);
    try {
      setPic(await api.changePicture(c));
      toast(done);
    } catch (e) {
      toast(e instanceof ApiError && e.status === 409 ? "The TV isn't on MEH.'s input." : "The TV didn't take it.");
    } finally {
      setPicBusy(false);
    }
  };
  const [voice, setVoice] = useState<VoiceStatus | null>(null);
  const [talkError, setTalkError] = useState<string | null>(null);
  useEffect(() => {
    api.voice().then(setVoice, () => undefined);
  }, []);
  const learnTalk = async () => {
    setTalkError(null);
    setVoice(voice?.talk.learning ? await api.cancelTalkLearn() : await api.learnTalk());
  };
  const [mc, setMc] = useState<MatchReport | null>(null);
  useEffect(() => {
    api.matchReport().then(setMc, () => undefined);
  }, []);
  const [yt, setYt] = useState<YouTubeStatus | null>(null);
  const [ytCode, setYtCode] = useState<{ code: string; url: string } | null>(null);
  useEffect(() => {
    api.youtube().then(setYt, () => undefined);
  }, []);
  const ytSignIn = async () => {
    if (yt?.signed_in) {
      setYt(await api.youtubeUnlink());
      toast("Signed out of YouTube.");
      return;
    }
    try {
      const c = await api.youtubeLink();
      setYtCode({ code: c.code, url: shortUrl(c.url) });
    } catch {
      toast("YouTube sign-in isn't set up on this box yet.");
    }
  };
  const nextSponsor = async () => onChange(await api.patchSettings({ sponsorblock: cycle(SPONSOR, settings.sponsorblock) }));
  const autoplay = settings.youtube_autoplay !== false;
  const toggleAutoplay = async () => onChange(await api.patchSettings({ youtube_autoplay: !autoplay }));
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
    if (e.type === "steam-install" && e.state === "done") toast("Steam is installed. Games is in the menu.");
    if (e.type === "steam-install" && e.state === "failed") toast(`Steam didn't install: ${e.error ?? "no reason given"}`);
    if (e.type === "youtube-link") {
      const { type: _t, state, ...st } = e;
      setYt(st);
      setYtCode(null);
      toast(state === "linked" ? `Signed in to YouTube${st.account?.name ? ` as ${st.account.name}` : ""}.` : "That code ran out. Try again.");
      return;
    }
    if (e.type === "talk-learn") {
      if (e.key !== null) {
        setTalkError(null);
        setVoice((v) => v && { ...v, talk: { key: e.key, label: e.label, learning: false } });
        toast(`Press ${e.label} and talk.`);
      } else if (e.error === "timeout") {
        setTalkError(null);
        setVoice((v) => v && { ...v, talk: { ...v.talk, learning: false } });
        toast("No button pressed. Nothing changed.");
      } else setTalkError(e.error);
      return;
    }
    if (e.type !== "switch-learn") return;
    if (e.key !== null) {
      setLearnError(null);
      onChange({ ...settings, switch: { key: e.key, label: e.label, learning: false } });
      toast(`${e.label} now switches between Steam and MEH.`);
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
  const toggleAnimations = async () => onChange(await api.patchSettings({ animations: !settings.animations }));
  const nextHeld = async () => onChange(await api.patchSettings({ held_pace: cycle(HELD, settings.held_pace ?? "steady") }));
  const toggleSaver = async () => onChange(await api.patchSettings({ screensaver: !settings.screensaver }));
  const toggleSaverOpens = async () => onChange(await api.patchSettings({ screensaver_opens: !settings.screensaver_opens }));
  const nextWait = async () => onChange(await api.patchSettings({ screensaver_minutes: next(SAVER_WAITS, settings.screensaver_minutes) }));
  const nextSleep = async () => onChange(await api.patchSettings({ tv_sleep_minutes: next(SLEEPS, settings.tv_sleep_minutes ?? 0) }));
  const nextDim = async () => onChange(await api.patchSettings({ night_dim: cycle(DIM, settings.night_dim ?? "off") }));
  const toggleRate = async () => onChange(await api.patchSettings({ match_frame_rate: !settings.match_frame_rate }));
  const nextPass = async () => onChange(await api.patchSettings({ audio_passthrough: cycle(PASS, settings.audio_passthrough) }));
  const nextChannels = async () => onChange(await api.patchSettings({ audio_channels: cycle(CHANNELS, settings.audio_channels) }));

  return (
    <FocusContext.Provider value={focusKey}>
      <div className="settings">
        <MainNav sections={sections} current="settings" />
        <Slide ref={ref} className="settings-body" axis="y">
          <h1>Settings</h1>

          <section className="setting">
            <div className="setting-text">
              <h2>Taglines <span className="setting-now">{settings.taglines ? "On" : "Off"}</span></h2>
              <p>Jokes in the loading screens, empty rows and errors. Off swaps every one for plain wording. Buttons are always plain.</p>
            </div>
            <Button focusKey="set:taglines" icon={settings.taglines ? "on" : "off"} onPress={toggleTaglines} className={`toggle${settings.taglines ? " on" : ""}`}>
              {settings.taglines ? "On" : "Off"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Menu <span className="setting-now">{settings.menu === "top" ? "Across the top" : "Left side"}</span></h2>
              <p>Down the left side, like Plex, or as a bar of tabs across the top.</p>
            </div>
            <Button focusKey="set:menu" icon={settings.menu === "top" ? "tabs" : "menu"} onPress={toggleMenu}>
              {settings.menu === "top" ? "Across the top" : "Left side"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Screensaver <span className="setting-now">{settings.screensaver ? `After ${settings.screensaver_minutes} min` : "Off"}</span></h2>
              <p>Backdrops from your library, mostly new and unwatched, after {settings.screensaver_minutes} minutes with no button pressed, or paused that long. Never while something plays. Any button wakes it; with “OK opens” on, OK opens the title on screen instead. By voice: “start the screensaver”.</p>
            </div>
            <div className="setting-actions">
              <Button focusKey="set:saver" icon={settings.screensaver ? "on" : "off"} onPress={toggleSaver} className={`toggle${settings.screensaver ? " on" : ""}`}>
                {settings.screensaver ? "On" : "Off"}
              </Button>
              <Button focusKey="set:saverwait" icon="clock" onPress={nextWait}>{settings.screensaver_minutes} min</Button>
              <Button focusKey="set:saveropens" icon={settings.screensaver_opens ? "on" : "off"} onPress={toggleSaverOpens} className={`toggle${settings.screensaver_opens ? " on" : ""}`}>
                {settings.screensaver_opens ? "OK opens" : "OK only wakes"}
              </Button>
              <Button focusKey="set:saverpreview" icon="image" onPress={startScreensaver}>Preview now</Button>
            </div>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Games <span className="setting-now">{games.installing ? `Installing: ${games.installing}…` : games.enabled ? "On" : "Off"}</span></h2>
              <p>
                Steam's Big Picture, from Games in the menu. In Big Picture, Exit to desktop comes back to MEH.
                {!games.installed && !games.installing && " Turning it on installs Steam first (from Flathub, about 1.5 GB)."}
              </p>
            </div>
            <Button focusKey="set:games" icon="gamepad" onPress={toggleGames}>
              {games.installing ? "Installing…" : games.enabled ? "On" : "Off"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Game controller <span className="setting-now">{pad.enabled ? (pad.connected.length ? pad.connected.join(", ") : "None connected") : "Off"}</span></h2>
              <p>
                A controller works as the remote: D-pad or left stick to move, A is OK, B is Back, Start is Play/Pause,
                Y searches the screen you're on, LB and RB change screens, and the Xbox button goes to Steam. Turning a controller on turns the TV on, to MEH. In Steam it's Steam's.
              </p>
            </div>
            <Button focusKey="set:pad" icon="gamepad" onPress={togglePad}>{pad.enabled ? "On" : "Off"}</Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Steam ⇄ MEH. button</h2>
              <p>
                One remote button flips the TV between Steam's Big Picture and MEH. Currently:{" "}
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
              <h2>Match frame rate <span className="setting-now">{settings.match_frame_rate ? "On" : "Off"}</span></h2>
              <p>The TV switches to the video's own rate while it plays (23.976 for most films), so pans don't judder, then back. The screen goes dark for a moment at each switch; playback waits for it.</p>
            </div>
            <Button focusKey="set:rate" icon={settings.match_frame_rate ? "on" : "off"} onPress={toggleRate} className={`toggle${settings.match_frame_rate ? " on" : ""}`}>
              {settings.match_frame_rate ? "On" : "Off"}
            </Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Audio passthrough <span className="setting-now">{PASS[settings.audio_passthrough]}</span></h2>
              <p>Sends Dolby audio to the TV as it is, for the TV or soundbar to decode. If a movie goes silent, the TV can't take that format: turn this down a step.</p>
            </div>
            <Button focusKey="set:pass" icon="audio" onPress={nextPass}>{PASS[settings.audio_passthrough]}</Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Audio channels <span className="setting-now">{CHANNELS[settings.audio_channels]}</span></h2>
              <p>What everything else is mixed to. Automatic follows the TV.</p>
            </div>
            <Button focusKey="set:channels" icon="audio" onPress={nextChannels}>{CHANNELS[settings.audio_channels]}</Button>
          </section>

          {pic?.available && (
            <section className="setting">
              <div className="setting-text">
                <h2>TV picture <span className="setting-now">{picLine(pic)}</span></h2>
                <p>
                  Set through the TV's own menu, which shows for a few seconds while it works. Night: {presetLine(pic.presets.night)}. Day: {presetLine(pic.presets.day)}. By voice: “backlight to 40”, “brightness down a bit”, “dim the TV”, “remember this as night”.
                </p>
                {picBusy && <p className="setting-live">Working the TV's menu…</p>}
              </div>
              <div className="setting-actions">
                <Button focusKey="set:night" icon="off" onPress={() => void changePicture({ preset: "night" }, "Dimmed.")}>Night</Button>
                <Button focusKey="set:day" icon="on" onPress={() => void changePicture({ preset: "day" }, "Brightened.")}>Day</Button>
              </div>
            </section>
          )}

          {pic?.available && settings.tv_sleep_minutes !== undefined && (
            <section className="setting">
              <div className="setting-text">
                <h2>TV sleep <span className="setting-now">{settings.tv_sleep_minutes ? `After ${sleepLabel(settings.tv_sleep_minutes)}` : "Off"}</span></h2>
                <p>Turns the TV off after this long with nothing playing and no button pressed. Paused counts as nothing playing. A minute before, MEH. says so, and any button keeps it on. Never during a game, or when the TV is on another input or one of its own apps.</p>
              </div>
              <Button focusKey="set:tvsleep" icon="clock" onPress={nextSleep}>{sleepLabel(settings.tv_sleep_minutes)}</Button>
            </section>
          )}

          {pic?.available && settings.night_dim !== undefined && (
            <section className="setting">
              <div className="setting-text">
                <h2>Night dimming <span className="setting-now">{settings.night_dim === "off" ? "Off" : `At ${DIM[settings.night_dim].replace("Midnight", "midnight")}`}</span></h2>
                <p>If a movie or show is still playing then (or starts before morning), the TV gets its Night picture, once a night. The first time the TV is on MEH. after 6 AM, the picture goes back to what it was, unless you changed it yourself.</p>
              </div>
              <Button focusKey="set:nightdim" icon="clock" onPress={nextDim}>{DIM[settings.night_dim]}</Button>
            </section>
          )}

          <section className="setting">
            <div className="setting-text">
              <h2>Voice <span className="setting-now">{voice === null ? "" : voice.available ? "On" : "Not set up"}</span></h2>
              <p>
                {voice?.available
                  ? <>Press the voice remote's talk button and say it (no need to hold it): “play Gran Turismo”, “get me Dune Part Three”, “turn it up”, “skip ahead five minutes”. Talk button: <strong>{voice.talk.label ?? "not set"}</strong></>
                  : "Needs a speech-to-text server (MEH_STT_URL in the box's env file)."}
              </p>
              {voice?.available && spoken.available && (
                <p>Spoken replies: <strong>{spoken.enabled ? "On" : "Off"}</strong>. MEH. says its answer out loud too, and turns down what's playing while it talks.</p>
              )}
              {voice?.talk.learning && <p className="setting-live">Press the remote's talk button…</p>}
              {talkError && <p className="setting-error">{talkError}</p>}
            </div>
            {voice?.available && (
              <div className="setting-actions">
                <Button focusKey="set:talk" icon="mic" onPress={() => void api.voiceListen().catch(() => undefined)}>Try it</Button>
                {spoken.available && (
                  <Button focusKey="set:spoken" icon="audio" onPress={() => void toggleSpoken()}>
                    {spoken.enabled ? "Spoken replies off" : "Spoken replies on"}
                  </Button>
                )}
                <Button focusKey="set:talkkey" icon={voice.talk.learning ? "close" : "remote"} onPress={() => void learnTalk()}>
                  {voice.talk.learning ? "Cancel" : voice.talk.key ? "Change talk button" : "Set talk button"}
                </Button>
                {voice.talk.key !== null && !voice.talk.learning && (
                  <Button focusKey="set:talkclear" icon="close" onPress={async () => setVoice(await api.clearTalkKey())}>Clear</Button>
                )}
              </div>
            )}
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Match check {mc && <span className="setting-now">{mc.findings.length ? `${mc.findings.length} to look at` : mc.ran_at ? "All good" : "Not run yet"}</span>}</h2>
              <p>Movies Plex may have matched to the wrong film (300 as a bikini parody), checked against Radarr and the folder names.</p>
            </div>
            <Button focusKey="set:matchcheck" icon="match" onPress={() => nav.push({ name: "matchcheck" })}>Review</Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>YouTube <span className="setting-now">{yt?.signed_in ? `Signed in${yt.account?.name ? ` as ${yt.account.name}` : ""}` : "Not signed in"}</span></h2>
              {ytCode ? (
                <PhoneCode {...ytCode} />
              ) : (
                <p>{yt?.signed_in ? "Like, subscribe and your playlists work from the couch."
                  : yt?.can_sign_in ? "Sign in with Google for likes, subscriptions and your playlists."
                  : "Sign-in needs a Google OAuth client on this box (MEH_GOOGLE_CLIENT_ID)."}
                {" "}{yt?.feeds ? "Your feeds come from your YouTube cookies." : "Your own feeds need your YouTube cookies on the box."}</p>
              )}
            </div>
            <Button focusKey="set:youtube" icon="youtube" onPress={() => void ytSignIn()}>{yt?.signed_in ? "Sign out" : ytCode ? "New code" : "Sign in"}</Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>SponsorBlock <span className="setting-now">{SPONSOR[settings.sponsorblock]}</span></h2>
              <p>Sponsor reads and "smash that subscribe" bits in YouTube videos, from SponsorBlock's crowd-sourced list.</p>
            </div>
            <Button focusKey="set:sponsor" icon="skip" onPress={nextSponsor}>{SPONSOR[settings.sponsorblock]}</Button>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Autoplay <span className="setting-now">{autoplay ? "On" : "Off"}</span></h2>
              <p>When a YouTube video ends, the next one in the row it came from starts. Next and Previous in the player work either way.</p>
            </div>
            <Button focusKey="set:autoplay" icon={autoplay ? "on" : "off"} onPress={() => void toggleAutoplay()}>{autoplay ? "On" : "Off"}</Button>
          </section>

          <SendSetting toast={toast} />

          <section className="setting">
            <div className="setting-text">
              <h2>Reclinarr</h2>
              <p>{rec?.enabled ? "Get It sends movies to Radarr and shows to Sonarr with these choices. Shows can also pick per request." : copy("noReclinarr")}</p>
            </div>
          </section>
          {rec?.movie && (
            <section className="setting">
              <div className="setting-text">
                <h2>Movies <span className="setting-now">{choiceLine(rec.movie)}</span></h2>
                <p>The quality Radarr looks for, and the folder it puts them in.</p>
              </div>
              <div className="setting-actions">
                <Button focusKey="set:mq" icon="film" onPress={() => void pickProfile("movie")}>Quality</Button>
                <Button focusKey="set:mf" icon="download" onPress={() => void pickRoot("movie")}>Folder</Button>
              </div>
            </section>
          )}
          {rec?.show && (
            <section className="setting">
              <div className="setting-text">
                <h2>Shows <span className="setting-now">{choiceLine(rec.show)} · {TV_MONITOR[rec.tv_monitor]}</span></h2>
                <p>Sonarr's quality and folder, and which episodes Get It asks for unless you choose.</p>
              </div>
              <div className="setting-actions">
                <Button focusKey="set:sq" icon="film" onPress={() => void pickProfile("show")}>Quality</Button>
                <Button focusKey="set:sf" icon="download" onPress={() => void pickRoot("show")}>Folder</Button>
                <Button focusKey="set:sm" icon="seasons" onPress={() => void patchRec({ tv_monitor: next(Object.keys(TV_MONITOR) as TvMonitor[], rec.tv_monitor) })}>Episodes</Button>
              </div>
            </section>
          )}

          <section className="setting">
            <div className="setting-text">
              <h2>Plex</h2>
              <p>{server ? `Linked to ${server}.` : "Linked."}</p>
            </div>
          </section>

          <section className="setting">
            <div className="setting-text">
              <h2>Animations <span className="setting-now">{settings.animations ? "On" : "Off"}</span></h2>
              <p>Rows, grids and pages slide to the next card instead of jumping, and the focus ring eases in. Off: every move jumps straight there.</p>
            </div>
            <Button focusKey="set:anim" icon={settings.animations ? "on" : "off"} onPress={toggleAnimations} className={`toggle${settings.animations ? " on" : ""}`}>
              {settings.animations ? "On" : "Off"}
            </Button>
          </section>

          {settings.animations && (
            <section className="setting">
              <div className="setting-text">
                <h2>Held arrows <span className="setting-now">{HELD[settings.held_pace ?? "steady"]}</span></h2>
                <p>How fast focus moves while you hold an arrow. Steady, slow and quick keep one pace (about 5, 4 and 8 moves a second); speeds up starts at 4 and works up to 8 the longer you hold.</p>
              </div>
              <Button focusKey="set:held" icon="remote" onPress={nextHeld}>{HELD[settings.held_pace ?? "steady"]}</Button>
            </section>
          )}

          <section className="setting">
            <div className="setting-text">
              <h2>System <span className="setting-now">{health === null ? "" : health.ok ? "All good" : "Something's off"}</span></h2>
              {health && (
                <p>
                  {Object.entries(health.checks).map(([name, c], i) => (
                    <span key={name}>{i ? " · " : ""}{PART[name] ?? name} {c.ok ? "✓" : <strong className="setting-error-inline">✗ {c.error}</strong>}</span>
                  ))}
                  <br />
                  MEH. {health.version}{health.build ? ` (${health.build})` : ""} · up {uptime(health.uptime_s)} · {health.memory_mb} MB · {health.free_gb} GB free
                  {health.problems[0] && <><br />Last problem: {health.problems[0].what} ({new Date(health.problems[0].t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })})</>}
                </p>
              )}
            </div>
            <div className="setting-actions">
              <Button focusKey="set:health" icon="restart" onPress={() => void api.health().then(setHealth, () => undefined)}>Check again</Button>
              <Button focusKey="set:reboot" icon="power" onPress={() => setRebootAsk(true)}>Reboot</Button>
            </div>
          </section>

          <section className="about">
            <div className="logo logo-large">MEH.</div>
            <p className="about-tagline">{taglines ? pickTagline() : PLAIN_TAGLINE}</p>
            <p className="muted">{copy("credit")}</p>
          </section>
        </Slide>
        {installAsk && (
          <Picker title="Install Steam?" onClose={() => {
            setInstallAsk(false);
            setFocus("set:games");
          }} options={[
            { id: 0, label: "Cancel", selected: false },
            { id: 1, label: "Install Steam", detail: "From Flathub, about 1.5 GB. A few minutes; Games turns on when it's done.", selected: false },
          ]} onPick={(o) => {
            setInstallAsk(false);
            setFocus("set:games");
            if (o.id === 1) api.installSteam().then(() => toast("Installing Steam…"), () => toast("Steam didn't start installing."));
          }} />
        )}
        {rebootAsk && (
          // Cancel first: a stray OK on Reboot shouldn't take the box down
          <Picker title="Reboot the box?" onClose={() => {
            setRebootAsk(false);
            setFocus("set:reboot");
          }} options={[
            { id: 0, label: "Cancel", selected: false },
            { id: 1, label: "Reboot now", detail: "Whatever's playing stops. MEH. is back in about a minute.", selected: false },
          ]} onPick={(o) => {
            setRebootAsk(false);
            if (o.id === 1) api.reboot().then(() => toast("Rebooting. Back in about a minute."), () => toast("The box didn't reboot."));
            else setFocus("set:reboot");
          }} />
        )}
      </div>
    </FocusContext.Provider>
  );
}
