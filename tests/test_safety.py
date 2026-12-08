from __future__ import annotations

import unittest


class RepeatedActionSafetyTests(unittest.TestCase):
    def test_identical_tool_key_is_stable(self) -> None:
        import json
        name, args = "focus_window", {"title_contains": "Spotify"}
        key = f"{name}:{json.dumps(args, sort_keys=True)}"
        self.assertEqual(key, 'focus_window:{"title_contains": "Spotify"}')


if __name__ == "__main__":
    unittest.main()
