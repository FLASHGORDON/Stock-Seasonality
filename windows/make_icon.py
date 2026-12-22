"""Write the app icon as a multi-size .ico for the .exe: python windows/make_icon.py <out.ico>.
The drawing is shared with the tray icon (seasonality.desktop_windows.icon_image)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from seasonality.desktop_windows import icon_image  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "build/windows/app.ico")
out.parent.mkdir(parents=True, exist_ok=True)
icon_image(256).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(out)
