"""The settings window: its theme, what each control does to the settings
file, and one window at a time. Built off screen (`show=False`).

    python -m unittest discover -s overlay -p "test_*.py"
"""

import colorsys
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import namedtuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings as cfg  # noqa: E402
import settings_window as sw  # noqa: E402

MIKU = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frames", "miku")


def saved(app):
    app.flush()
    with open(app.path, encoding="utf-8") as f:
        return json.load(f)


def center(widget):
    x, y, w, h = widget.box
    return x + w / 2, y + h / 2


def click(app, widget, x=None, y=None):
    cx, cy = center(widget)
    x, y = (cx if x is None else x), (cy if y is None else y)
    app.grabbed = widget
    widget.press(x, y)
    app.grabbed = None
    widget.release(x, y)


class Theme(unittest.TestCase):
    def test_mikus_colors(self):
        theme = sw.load_theme(MIKU)
        self.assertEqual((theme.name, theme.primary, theme.accent), ("Miku", (57, 197, 187), (246, 130, 154)))
        self.assertEqual(theme.subtitle, "ミクの設定")

    def test_a_character_without_one_gets_the_fallback(self):
        folder = os.path.join(tempfile.mkdtemp(), "teto")
        os.makedirs(folder)
        with open(os.path.join(folder, sw.THEME_FILE), "w", encoding="utf-8") as f:
            json.dump({"colors": {"primary": "#FF0000", "accent": "pink"}, "name": 3}, f)
        theme = sw.load_theme(folder)
        self.assertEqual(theme.name, "Teto")
        self.assertEqual(theme.primary, (255, 0, 0))
        self.assertEqual(theme.accent, sw.rgb(sw.FALLBACK["accent"]))  # not a color: the fallback's

    def test_teal_and_pink_meet_in_a_pastel_not_gray(self):
        middle = sw.blend((57, 197, 187), (246, 130, 154), 0.5)
        hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in middle))
        self.assertGreater(saturation, 0.2)
        self.assertGreater(value, 0.85)
        self.assertTrue(0.6 < hue < 0.85, hue)  # lavender
        self.assertEqual(sw.blend((57, 197, 187), (246, 130, 154), 0.0), (57, 197, 187))
        self.assertEqual(sw.blend((57, 197, 187), (246, 130, 154), 1.0), (246, 130, 154))


class Window(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.app = sw.App(self.state, MIKU, show=False, scale=1.0)

    def tearDown(self):
        self.app.root.destroy()

    def widget(self, kind, n=0):
        return [w for w in self.app.widgets if isinstance(w, kind)][n]

    def toggle(self, key):
        return next(w for w in self.app.widgets if isinstance(w, sw.Toggle) and key in w.keys)

    def test_it_draws_at_the_displays_scale(self):
        self.assertEqual(self.app.image().size, (sw.WIDTH, 996))
        big = sw.App(self.state, MIKU, show=False, scale=1.5)
        try:
            self.assertEqual(big.image().size, (round(sw.WIDTH * 1.5), 1494))
        finally:
            big.root.destroy()

    def test_a_size_preset_and_the_slider(self):
        choice, slider = self.widget(sw.Choice), self.widget(sw.Slider)
        x, y, w, h = choice.box
        click(self.app, choice, x + w * 0.9)
        self.assertEqual(saved(self.app), {"size": 560})
        # A drag shows at once and is saved when let go.
        sx, sy, sw_, sh = slider.box
        slider.press(sx + 11, sy + sh / 2)
        self.assertEqual(self.app.prefs.size, cfg.SIZE_RANGE[0])
        self.assertEqual(saved(self.app), {"size": 560})
        slider.release(sx + sw_ - 11, sy + sh / 2)
        self.assertEqual(saved(self.app), {"size": cfg.SIZE_RANGE[1]})
        slider.wheel(-1)
        self.assertEqual(saved(self.app), {"size": cfg.SIZE_RANGE[1] - sw.SIZE_STEP})

    def test_letting_go_saves_at_once(self):
        slider = self.widget(sw.Slider)
        x, y, w, h = slider.box
        Event = namedtuple("Event", "x y")
        self.app.on_press(Event(x + 11, y + h / 2))
        self.app.on_drag(Event(x + w / 2, y + h / 2))
        self.assertFalse(os.path.exists(self.app.path))  # not while dragging
        self.app.on_release(Event(x + w - 11, y + h / 2))
        self.assertIsNone(self.app.save_job)
        with open(self.app.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"size": cfg.SIZE_RANGE[1]})
        slider.wheel(-1)  # a wheel's notches are gathered first
        self.assertIsNotNone(self.app.save_job)

    def test_a_drag_redraws_only_what_shows_the_size(self):
        slider = self.widget(sw.Slider)
        x, y, w, h = slider.box
        slider.press(x + 11, y + h / 2)
        before = {id(widget): widget.drawn for widget in self.app.widgets}
        slider.drag(x + w / 2, y + h / 2)
        redrawn = {type(widget).__name__ for widget in self.app.widgets if widget.drawn is not before[id(widget)]}
        self.assertEqual(redrawn, {"Label", "Choice", "Slider", "Preview"})
        self.assertEqual(sum(widget.drawn is not before[id(widget)] for widget in self.app.widgets), 4)

    def test_calm_and_the_agents_toggle(self):
        calm = self.toggle("calm")
        click(self.app, calm)
        self.assertEqual(saved(self.app), {"calm": True})
        agents = self.toggle("beamForAgents")
        click(self.app, agents)
        self.assertEqual(saved(self.app), {"calm": True, "beamForAgents": False})

    def test_smooth_sparkles_wait_on_calm_mode(self):
        smooth = self.toggle("smooth")
        click(self.app, smooth)
        self.assertEqual(saved(self.app), {"smooth": True})
        click(self.app, self.toggle("calm"))
        self.assertFalse(smooth.enabled)  # calm draws no particles
        self.assertIsNone(self.app.widget_at(*center(smooth)))  # greyed: it takes no click
        self.assertEqual(saved(self.app), {"calm": True, "smooth": True})

    def test_the_aura_off_and_back_on_keeps_its_tiers(self):
        aura, tiers = self.toggle("aura"), self.widget(sw.Tiers)
        x, y, w, h = tiers.box
        # The first knob, dragged far right, stops short of the second.
        first = x + tiers._x(300_000)
        tiers.press(first, y + h * 0.58)
        tiers.drag(x + w, y + h * 0.58)
        tiers.release(x + w, y + h * 0.58)
        self.assertEqual(saved(self.app), {"aura": [390_000, 400_000, 500_000]})
        click(self.app, aura)
        self.assertEqual(saved(self.app), {"aura": False})
        self.assertFalse(tiers.enabled)
        click(self.app, aura)
        self.assertEqual(saved(self.app), {"aura": [390_000, 400_000, 500_000]})

    def test_the_beam_after_long_rounds(self):
        toggle, minutes = self.toggle("beamAfter"), self.widget(sw.Slider, 1)
        x, y, w, h = minutes.box
        minutes.press(x + w - 11, y + h / 2)
        minutes.release(x + w - 11, y + h / 2)
        self.assertEqual(saved(self.app), {"beamAfter": sw.BEAM_SHOWN[1]})
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {"beamAfter": False})
        self.assertFalse(minutes.enabled)
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {"beamAfter": sw.BEAM_SHOWN[1]})

    def test_cursor_magic_after_rounds_of(self):
        toggle = self.toggle("magicAfter")
        minutes = next(w for w in self.app.widgets if isinstance(w, sw.Slider) and "magicAfter" in w.keys)
        self.assertFalse(minutes.enabled)  # off by default
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {"magicAfter": sw.MAGIC_ON})
        x, y, w, h = minutes.box
        minutes.press(x + 11, y + h / 2)
        minutes.release(x + 11, y + h / 2)
        self.assertEqual(saved(self.app), {"magicAfter": 0})  # every round: still on
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {})
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {"magicAfter": 0})

    def test_reset_brings_back_the_defaults(self):
        cfg.save(self.app.path, size=300, calm=True)
        self.app.poll()
        self.assertEqual((self.app.prefs.size, self.app.prefs.calm), (300, True))
        click(self.app, next(w for w in self.app.widgets if isinstance(w, sw.Button) and w.words == "Reset all"))
        self.assertEqual(saved(self.app), {})

    def test_a_change_made_elsewhere_shows(self):
        before = self.app.image().tobytes()
        cfg.save(self.app.path, size=600)
        self.app.poll()
        self.assertEqual(self.app.prefs.size, 600)
        self.assertNotEqual(self.app.image().tobytes(), before)

    def test_a_value_past_the_sliders_end_is_kept(self):
        cfg.save(self.app.path, beamAfter=90, aura=(300_000, 400_000, 2_000_000))
        self.app.poll()
        self.app.refresh()
        self.assertEqual((self.app.prefs.beamAfter, self.app.prefs.aura[2]), (90, 2_000_000))
        click(self.app, self.widget(sw.Toggle, 0))  # something else changes
        self.assertEqual(saved(self.app)["beamAfter"], 90)


def a_wav(path, seconds):
    """A silent WAV `seconds` long."""
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * round(8000 * seconds))
    return path


class Sounds(unittest.TestCase):
    """The sound card and the sounds page. Nothing is heard: the player is stood in for."""

    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.app = sw.App(self.state, MIKU, show=False, scale=1.0)
        self.played = []
        test = self

        class Player:
            def play(self, path, volume, priority=0, force=False):
                test.played.append((os.path.relpath(path, os.path.join(MIKU, "..")) if "frames" in path else
                                    os.path.basename(path), volume, force))
                return True

        self.app.player = Player()

    def tearDown(self):
        self.app.root.destroy()

    def button(self, words, n=0):
        return [w for w in self.app.widgets if isinstance(w, sw.Button) and w.words == words][n]

    def row(self, kind, moment):
        """A moment's widget of `kind` on the sounds page, by row."""
        return [w for w in self.app.widgets if isinstance(w, kind) and "sounds" in w.keys][cfg.MOMENTS.index(moment)]

    def test_the_card_turns_sound_on_and_sets_the_volume(self):
        on = next(w for w in self.app.widgets if isinstance(w, sw.Toggle) and w.keys == {"sound"})
        volume = next(w for w in self.app.widgets if isinstance(w, sw.Slider) and "volume" in w.keys)
        self.assertFalse(volume.enabled)  # sound is off by default
        click(self.app, on)
        self.assertTrue(volume.enabled)
        x, y, w, h = volume.box
        click(self.app, volume, x + w - 11)
        self.assertEqual(saved(self.app), {"sound": True, "volume": 100})
        volume.wheel(-1)
        self.assertEqual(saved(self.app), {"sound": True, "volume": 100 - sw.VOLUME_STEP})

    def test_choose_sounds_is_a_page_of_its_own(self):
        size = self.app.image().size
        click(self.app, self.button("Choose sounds…"))
        self.assertEqual(self.app.page, "sounds")
        self.assertEqual(self.app.image().size, size)
        self.app.on_escape()
        self.assertEqual(self.app.page, "settings")
        self.app.show_page("sounds")
        click(self.app, self.button("Back"))
        self.assertEqual(self.app.page, "settings")

    def test_a_moment_off_and_on_keeps_a_file_of_yours(self):
        cfg.save(self.app.path, sounds={**cfg.SOUNDS, "done": "ding.wav"})
        self.app.poll()
        app = sw.App(self.state, MIKU, show=False, scale=1.0)  # one opened with a file picked already
        try:
            app.show_page("sounds")
            toggle = [w for w in app.widgets if isinstance(w, sw.Toggle) and "sounds" in w.keys][1]
            click(app, toggle)
            self.assertEqual(saved(app)["sounds"], {"done": False})
            click(app, toggle)
            self.assertEqual(saved(app)["sounds"], {"done": "ding.wav"})
        finally:
            app.root.destroy()

    def test_try_plays_hers_at_the_volume_even_with_sound_off(self):
        self.app.show_page("sounds")
        click(self.app, self.button("Try", cfg.MOMENTS.index("intro")))  # intro is off: hers anyway
        self.assertEqual(self.played, [(os.path.join("miku", "sounds", "intro.wav"), 60, True)])

    def test_a_file_picked_is_copied_in_played_and_can_go_back_to_hers(self):
        self.app.show_page("sounds")
        source = a_wav(os.path.join(tempfile.mkdtemp(), "My Bell.wav"), 0.5)
        self.assertTrue(self.app.adopt_sound("waiting", source))
        self.assertEqual(os.listdir(os.path.join(self.state, "sounds")), ["My Bell.wav"])
        self.assertEqual(saved(self.app)["sounds"], {"waiting": "My Bell.wav"})
        self.assertEqual(self.played, [("My Bell.wav", 60, True)])
        self.assertEqual(self.app.sound_words("waiting")[0], "My Bell.wav")
        default = self.row(sw.Button, "waiting")
        self.assertTrue(default.enabled)
        click(self.app, default)
        self.assertNotIn("sounds", saved(self.app))
        self.assertFalse(default.enabled)

    def test_the_same_file_again_is_not_copied_twice_and_another_is_numbered(self):
        folder = tempfile.mkdtemp()
        first = a_wav(os.path.join(folder, "bell.wav"), 0.5)
        self.assertTrue(self.app.adopt_sound("done", first))
        self.assertTrue(self.app.adopt_sound("beam", first))
        other = a_wav(os.path.join(tempfile.mkdtemp(), "bell.wav"), 0.7)
        self.assertTrue(self.app.adopt_sound("error", other))
        self.assertEqual(sorted(os.listdir(os.path.join(self.state, "sounds"))), ["bell-2.wav", "bell.wav"])
        self.assertEqual(saved(self.app)["sounds"], {"done": "bell.wav", "beam": "bell.wav", "error": "bell-2.wav"})
        # One already in the folder is taken where it is.
        self.assertTrue(self.app.adopt_sound("magic", os.path.join(self.state, "sounds", "bell-2.wav")))
        self.assertEqual(len(os.listdir(os.path.join(self.state, "sounds"))), 2)

    def test_too_long_or_not_a_sound_is_refused(self):
        long = a_wav(os.path.join(tempfile.mkdtemp(), "song.wav"), 9)
        self.assertFalse(self.app.adopt_sound("done", long))
        self.assertIn("up to 8 s", self.app.problem)
        text = os.path.join(tempfile.mkdtemp(), "notes.mp3")
        with open(text, "w") as f:
            f.write("not a sound")
        self.assertFalse(self.app.adopt_sound("done", text))
        self.assertIn("does not play", self.app.problem)
        self.assertFalse(os.path.exists(self.app.path))  # nothing saved
        self.assertEqual(self.played, [])

    def test_a_missing_file_says_hers_plays(self):
        cfg.save(self.app.path, sounds={**cfg.SOUNDS, "beam": "gone.wav", "magic": True})
        self.app.poll()
        self.assertEqual(self.app.sound_words("beam")[0], "gone.wav is missing: hers plays")
        self.assertEqual(self.app.sound_words("magic")[0], "Miku's own")
        self.assertEqual(self.app.sound_words("intro")[0], "None")

    def test_names_a_folder_could_not_hold_are_made_safe(self):
        self.assertEqual(sw.safe_name("C:/x/a:b*c.MP3"), "a_b_c.mp3")
        self.assertEqual(sw.safe_name("C:/x/" + "y" * 200 + ".wav"), "y" * 100 + ".wav")
        self.assertTrue(cfg.SOUND_FILE.match(sw.safe_name('C:/x/<"?>.wav')))

    def test_the_waiting_slider(self):
        self.app.show_page("sounds")
        slider = next(w for w in self.app.widgets if isinstance(w, sw.Slider) and "waitingAfter" in w.keys)
        x, y, w, h = slider.box
        click(self.app, slider, x + 11)
        self.assertEqual(saved(self.app), {"waitingAfter": 10})


class Character(unittest.TestCase):
    """The character card: a tile per character, a pick for the session."""

    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.said = []
        self.say, sw.say = sw.say, self.said.append
        self.app = sw.App(self.state, MIKU, show=False, scale=1.0, session="s1", project="webapp")

    def tearDown(self):
        sw.say = self.say
        self.app.root.destroy()

    def tile(self, name):
        tiles = next(w for w in self.app.widgets if isinstance(w, sw.Characters))
        x, y, w, h = tiles.box
        i = [n for n, _, _ in self.app.cast].index(name)
        return tiles, x + (i + 0.5) * (tiles._width() + tiles.gap) - tiles.gap / 2, y + h / 2

    def test_every_character_with_idle_art_has_a_tile(self):
        self.assertEqual([n for n, _, _ in self.app.cast], ["miku", "yunseul"])
        self.assertEqual(self.app.cast[1][1].name, "Yunseul")

    def test_a_pick_tells_the_mod_and_takes_on_her_colors(self):
        before = self.app.image().tobytes()
        tiles, x, y = self.tile("yunseul")
        click(self.app, tiles, x, y)
        self.assertEqual(self.said, ["character yunseul remember"])
        self.assertEqual((self.app.character, self.app.theme.name), ("yunseul", "Yunseul"))
        self.assertNotEqual(self.app.image().tobytes(), before)
        tiles, x, y = self.tile("yunseul")  # the one shown: nothing to do
        click(self.app, tiles, x, y)
        self.assertEqual(len(self.said), 1)

    def test_remember_off_picks_for_this_session_alone(self):
        remember = [w for w in self.app.widgets if isinstance(w, sw.Toggle)][-1]
        click(self.app, remember)
        self.assertFalse(self.app.remember)
        click(self.app, *self.tile("yunseul"))
        self.assertEqual(self.said, ["character yunseul session"])

    def test_it_follows_the_sessions_character(self):
        os.makedirs(os.path.join(self.state, "sessions"))
        with open(os.path.join(self.state, "sessions", "s1.json"), "w", encoding="utf-8") as f:
            json.dump({"frame": "idle", "character": "yunseul"}, f)
        self.app.poll()
        self.assertEqual(self.app.character, "yunseul")
        self.assertEqual(self.said, [])  # the mod knows already


class Updates(unittest.TestCase):
    """The updates card: her version, what is new, the daily check, the update."""

    def setUp(self):
        self.state = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.state, "sessions"))
        self.said = []
        self.say, sw.say = sw.say, self.said.append
        self.app = sw.App(self.state, MIKU, show=False, scale=1.0, session="s1", project="webapp")

    def tearDown(self):
        sw.say = self.say
        self.app.root.destroy()

    def session(self, update):
        with open(os.path.join(self.state, "sessions", "s1.json"), "w", encoding="utf-8") as f:
            json.dump({"frame": "idle", "update": update}, f)
        self.app.poll()

    def offer(self):
        return next(w for w in self.app.widgets if isinstance(w, sw.Offer))

    def test_it_shows_her_version_and_whats_new(self):
        version = self.app.release["version"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")  # from her plugin.json
        headline, note = self.app.release_lines()
        self.assertEqual(headline, f"New in v{version}")
        self.assertTrue(note)
        self.assertFalse(self.offer().enabled)  # nothing to offer

    def test_turning_the_check_on_asks_the_mod_to_look_now(self):
        toggle = next(w for w in self.app.widgets if isinstance(w, sw.Toggle) and "checkUpdates" in w.keys)
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {"checkUpdates": True})
        self.assertEqual(self.said, ["check"])
        click(self.app, toggle)
        self.assertEqual(saved(self.app), {})
        self.assertEqual(self.said, ["check"])  # off: nothing to look at

    def test_send_one_now_asks_the_mod_for_her_call(self):
        click(self.app, next(w for w in self.app.widgets if isinstance(w, sw.Button) and w.words == "Send one now"))
        self.assertEqual(self.said, ["magic"])
        self.assertFalse(os.path.exists(self.app.path))  # a try, not a setting

    def test_a_newer_version_is_offered_and_its_update_followed(self):
        self.session({"version": "0.15.0", "route": "marketplace", "latest": "0.16.0"})
        self.assertEqual(self.app.release_lines()[0], "v0.16.0 is out!")
        self.assertTrue(self.offer().enabled)
        self.assertEqual(self.app.release_offer(), "Update to v0.16.0")
        click(self.app, self.offer())
        self.assertEqual(self.said, ["update"])
        self.assertEqual(self.app.release_lines()[0], "Updating…")
        self.assertFalse(self.offer().enabled)  # once

        self.session({"version": "0.15.0", "route": "marketplace", "latest": "0.16.0", "state": "updated",
                      "message": "Type /reload-plugins to meet her new version."})
        self.assertEqual(self.app.release_lines(), ("Updated!", "Type /reload-plugins to meet her new version."))
        self.assertFalse(self.offer().enabled)

    def test_a_version_installed_meanwhile_asks_for_a_reload_not_an_update(self):
        self.session({"version": "0.18.0", "route": "marketplace", "latest": "0.19.0", "installed": "0.19.0"})
        self.assertEqual(self.app.release_lines(), ("v0.19.0 is installed", "Type /reload-plugins in her session to meet her."))
        self.assertEqual(self.app.release_offer(), "")

    def test_a_failed_update_can_be_tried_again(self):
        self.session({"version": "0.15.0", "route": "clone", "state": "failed", "message": "fatal: no"})
        self.assertEqual(self.app.release_lines(), ("The update failed", "fatal: no"))
        self.assertEqual(self.app.release_offer(), "Try again")

    def test_after_an_update_it_leads_with_news_since_the_version_before(self):
        self.app.notes = {"0.17.0": [{"text": "A fix.", "kind": "fix"}], "0.16.3": ["Smooth sparkles."],
                          "0.16.1": ["Seen already."]}
        self.session({"version": "0.17.0", "route": "clone", "from": "0.16.1"})
        self.assertEqual(self.app.release_lines(), ("New since v0.16.1", "Smooth sparkles."))

    def test_whats_new_reads_lines_and_fixes_by_the_mods_rules(self):
        data = {"0.17.0": ["News.", {"text": "A fix.", "kind": "fix"}, 3, {"kind": "fix"}, " "],
                "0.16.10": ["Ten."], "0.16.9": ["Nine."], "0.18.0": ["Not out."], "beta": ["No."], "0.16.8": "not a list"}
        self.assertEqual(sw.notes_between(data, "0.16.9", "0.17.0"), [
            sw.News("0.17.0", "News.", False), sw.News("0.17.0", "A fix.", True), sw.News("0.16.10", "Ten.", False)])
        self.assertEqual([n.version for n in sw.notes_between(data, None, "0.17.0")], ["0.17.0", "0.17.0", "0.16.10", "0.16.9"])
        self.assertEqual(sw.headline([sw.News("1", "fix", True), sw.News("1", "news", False)]).text, "news")
        self.assertEqual(sw.headline([sw.News("1", "fix", True)]).text, "fix")
        self.assertIsNone(sw.headline([]))

    def test_every_versions_news_is_a_page_of_its_own(self):
        self.session({"version": "0.18.0", "route": "clone", "from": "0.16.1"})
        size = self.app.image().size
        click(self.app, next(w for w in self.app.widgets if isinstance(w, sw.Link) and w.words.startswith("What's new")))
        self.assertEqual(self.app.page, "news")
        self.assertEqual(self.app.image().size, size)  # the window keeps its size
        log = next(w for w in self.app.widgets if isinstance(w, sw.Changelog))
        self.assertEqual(log.since, "0.16.1")
        self.assertEqual(log.news[0].version, "0.18.0")  # newest first, from her own whatsnew.json
        self.assertGreater(log.most(), 0)  # more than fits: it scrolls
        log.wheel(-1)
        self.assertEqual(log.offset, round(sw.SCROLL_STEP * self.app.u))
        log.wheel(-1000)
        self.assertEqual(log.offset, log.most())
        x, y = center(log)
        log.press(x, y)
        log.drag(x, y + 40)
        log.release(x, y + 40)
        self.assertEqual(log.offset, log.most() - 40)
        log.wheel(1000)
        self.assertEqual(log.offset, 0)

        self.app.on_escape()  # back, not closed
        self.assertEqual(self.app.page, "settings")
        self.app.show_page("news")
        click(self.app, next(w for w in self.app.widgets if isinstance(w, sw.Button) and w.words == "Back"))
        self.assertEqual(self.app.page, "settings")

    def test_long_words_wrap_and_are_cut_to_fit(self):
        lines = sw.wrap("one two three four five six seven eight nine ten", "regular", 12, 80, 2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))
        self.assertTrue(all(sw.text_width(line, "regular", 12) <= 80 for line in lines))


class OneWindow(unittest.TestCase):
    def test_a_second_window_brings_the_first_forward(self):
        state = tempfile.mkdtemp()
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with open(os.path.join(state, sw.LOCK_FILE), "w", encoding="utf-8") as f:
                json.dump({"pid": holder.pid}, f)
            self.assertFalse(sw.claim(state))
            self.assertTrue(os.path.exists(os.path.join(state, sw.RAISE_FILE)))
        finally:
            holder.kill()
            holder.wait()
        self.assertTrue(sw.claim(state))  # its window is gone: this one is the window
        with open(os.path.join(state, sw.LOCK_FILE), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"pid": os.getpid()})

    def test_another_sessions_window_hands_over(self):
        state = tempfile.mkdtemp()
        # Stands in for the open window: closes once asked to hand over.
        watch = (
            "import json, os, sys, time\n"
            "path = os.path.join(sys.argv[1], 'settings-window.raise')\n"
            "for _ in range(200):\n"
            "    try:\n"
            "        if json.load(open(path)).get('handover'): break\n"
            "    except (OSError, ValueError): pass\n"
            "    time.sleep(0.02)\n"
        )
        holder = subprocess.Popen([sys.executable, "-c", watch, state])
        try:
            with open(os.path.join(state, sw.LOCK_FILE), "w", encoding="utf-8") as f:
                json.dump({"pid": holder.pid, "session": "a"}, f)
            self.assertFalse(sw.claim(state, "a"))  # the same session's: it comes forward
            self.assertTrue(sw.claim(state, "b"))  # another's: it closes for this one
            self.assertIsNotNone(holder.poll())
        finally:
            holder.kill()
            holder.wait()
        with open(os.path.join(state, sw.LOCK_FILE), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"pid": os.getpid(), "session": "b"})


class Notifications(unittest.TestCase):
    """The notifications page: her call, prompts from elsewhere, her away note."""

    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.app = sw.App(self.state, MIKU, show=False, scale=1.0)

    def tearDown(self):
        self.app.root.destroy()

    def switch(self, key):
        return next(w for w in self.app.widgets if isinstance(w, sw.Toggle) and w.keys == {key})

    def test_it_is_a_page_of_its_own_from_the_magic_card(self):
        size = self.app.image().size
        click(self.app, next(w for w in self.app.widgets if isinstance(w, sw.Button) and w.words == "Notifications & helpers…"))
        self.assertEqual(self.app.page, "notify")
        self.assertEqual(self.app.image().size, size)
        self.app.on_escape()
        self.assertEqual(self.app.page, "settings")

    def test_each_is_off_until_turned_on(self):
        self.app.show_page("notify")
        for key in ("nudge", "remote", "away", "messages", "codex"):
            self.assertFalse(getattr(self.app.prefs, key))
            click(self.app, self.switch(key))
        self.assertEqual(saved(self.app), {"nudge": True, "remote": True, "away": True, "messages": True, "codex": True})
        click(self.app, self.switch("remote"))
        self.assertEqual(saved(self.app), {"nudge": True, "away": True, "messages": True, "codex": True})

    def test_the_call_says_how_long_she_waits(self):
        self.app.show_page("notify")
        self.app.change(waitingAfter=45)
        words = [w.words() for w in self.app.widgets if isinstance(w, sw.Label) and "nudge" in w.keys]
        self.assertTrue(any("45 s" in line for line in words), words)

    def test_her_messenger_is_pictured_in_her_style(self):
        pictures = sw.messenger_sprites(MIKU, 420)
        self.assertEqual(set(pictures), {"messenger", "away_note", "guest_open"})
        self.assertEqual(sw.messenger_sprites(os.path.join(self.state, "nobody"), 420), {})


if __name__ == "__main__":
    unittest.main()
