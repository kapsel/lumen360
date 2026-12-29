Desktop builds of Lumen360 for the BLK360 G1. Changes: see [CHANGELOG.md](https://github.com/kapsel/lumen360/blob/main/CHANGELOG.md).

| system | file |
|---|---|
| macOS, Apple silicon | `Lumen360-…-macos-arm64.dmg` |
| Windows 10/11, 64-bit | `Lumen360-…-windows-x64.zip` |
| Linux, x86-64 (glibc 2.35+, e.g. Ubuntu 22.04+) | `Lumen360-…-linux-x86_64.tar.gz` |

**macOS:** open the `.dmg` and drag Lumen360 to Applications. The app is not notarized by Apple,
so the first start is blocked: open **System Settings → Privacy & Security** and choose
**Open Anyway** (or run `xattr -dr com.apple.quarantine /Applications/Lumen360.app`). When asked,
allow Lumen360 to find devices on your local network; it needs that to reach the scanner.

Intel Macs have no build (the E57 reader library used by the 3D viewer has no Intel macOS
package); run Lumen360 from source there, see the README.

**Windows:** unzip and run `Lumen360\lumen360.exe`. SmartScreen may warn about an unknown
publisher: choose **More info → Run anyway**.

**Linux:** unpack and run `Lumen360/Lumen360`. Needs the usual desktop libraries, on Debian/Ubuntu
`sudo apt install libegl1 libxkbcommon-x11-0 libxcb-cursor0`.

Not affiliated with or endorsed by Leica Geosystems.
