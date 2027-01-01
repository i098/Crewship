import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
RULE = "at most one panel is open, Escape closes the top one, and focus returns to the button that opened it"


def test_panel_rule_holds_in_every_order_of_moves():
    result = subprocess.run(
        ["node", str(ROOT / "site/menu-check.mjs")], text=True, capture_output=True
    )
    assert result.returncode == 0, f"{RULE}\n{result.stderr}"
    assert "Panel rule held" in result.stdout
    assert "Menu text is set with textContent, not HTML" in result.stdout
