import os
import re
import unittest

from game import i18n, sim
from game.lang import en, sr
from shared import updater
from tests.helpers import ROOT

# Keys built at runtime (f-strings / lookup tables), listed so the check below covers them too.
DYNAMIC_KEYS = (
    [f"mode.{m}" for m in sim.GAME_MODES]
    + [f"difficulty.{d}" for d in sim.DIFFICULTIES]
    + ["effect.shield_name", "effect.boost", "effect.slow"]
    + [f"name.err_{n}" for n in ("password", "rate", "exists", "invalid", "server")]
    + ["friends.accepted", "friends.rejected", "friends.action_failed"]
    + [f"settings.upload_{n}" for n in ("jump", "death", "score", "powerup", "music")]
    + [f"update.err_{code}" for code in updater.ERROR_CODES]
    + [f"mp.state_{n}" for n in ("lobby", "alive", "dead", "ready")]
    + ["lobby.private", "lobby.code_copied", "mp.status_waiting"]
)


class TranslationTests(unittest.TestCase):
    def test_languages_have_identical_keys(self):
        self.assertEqual(set(en.STRINGS), set(sr.STRINGS))

    def test_every_key_used_in_code_exists(self):
        used = set(DYNAMIC_KEYS)
        for folder in ("game", "shared"):
            for dirpath, _dirs, files in os.walk(os.path.join(ROOT, folder)):
                for name in files:
                    if name.endswith(".py") and "lang" not in dirpath:
                        with open(os.path.join(dirpath, name), encoding="utf-8") as fh:
                            text = fh.read()
                        used |= set(re.findall(r"\bt\(\s*\"([a-z_0-9.]+)\"", text))
        for achievement in ("first_steps", "master", "legend", "collector", "survivor", "persistent"):
            used |= {f"ach.{achievement}.title", f"ach.{achievement}.desc"}
        missing = sorted(k for k in used if k not in en.STRINGS and not k.endswith("."))
        self.assertEqual(missing, [])

    def test_placeholders_match_between_languages(self):
        pattern = re.compile(r"{(\w+)}")
        for key, text in en.STRINGS.items():
            self.assertEqual(set(pattern.findall(text)), set(pattern.findall(sr.STRINGS[key])), key)

    def test_t_formats_and_falls_back(self):
        i18n.set_language("sr")
        self.assertEqual(i18n.t("hud.points", points=3), "Poeni: 3")
        self.assertEqual(i18n.t("no.such.key"), "no.such.key")
        i18n.set_language("xx")
        self.assertEqual(i18n.get_language(), "en")
        self.assertEqual(i18n.t("hud.hint_jump", key="SPACE"), "Press SPACE or click to jump")


if __name__ == "__main__":
    unittest.main()
