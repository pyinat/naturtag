# {fa}`download` Installation
Downloads can be found on [GitHub Releases](https://github.com/pyinat/naturtag/releases).
Platform-specific installation instructions are below:

<!-- TODO: portable (.tar.gz) download links & instructions -->

```{warning}
These packages and installers have not yet been thoroughly tested on all platforms.
Please [create a bug report](https://github.com/pyinat/naturtag/issues/new) if you encounter any installation issues!
```

## CLI (`nt`)
The `nt` command-line tool is included with all platform packages:
* **Debian, Fedora, Arch:** `nt` is added to PATH automatically.
* **Windows:** `nt` is added to PATH by the installer (optional, enabled by default).
  Use `nt` rather than `naturtag` for CLI commands, since `naturtag.exe` has no console window to show output in.
* **AppImage:** pass CLI subcommands to the AppImage itself, for example `./naturtag.AppImage tag -t 48978 image.jpg`.
* **macOS:** add it to PATH manually:
  ```sh
  # Add to your shell profile (~/.zshrc, ~/.bash_profile, etc.)
  export PATH="/Applications/naturtag.app/Contents/MacOS:$PATH"
  ```

::::{tab-set}

:::{tab-item} Debian
A DEB package is available for Debian, Ubuntu, and derivatives. Download
[naturtag.deb](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.deb)
and run:
```
sudo dpkg -i naturtag.deb
```
:::

:::{tab-item} Fedora
An RPM package is available for Fedora, RHEL, and derivatives. Download
[naturtag.rpm](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.rpm)
and run:
```
sudo rpm -i naturtag.rpm
```
:::

:::{tab-item} Arch
A pacman package is available for Arch Linux and derivatives. Download
[naturtag.pkg.tar.zst](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.pkg.tar.zst)
and run:
```
sudo pacman -U naturtag.pkg.tar.zst
```
:::

:::{tab-item} Linux (Other)
For other Linux distributions, a portable AppImage is available. Download
[naturtag.AppImage](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.AppImage)
and run:
```
chmod +x naturtag.AppImage
./naturtag.AppImage
```

A Flatpak bundle is also available. Download
[naturtag.flatpak](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.flatpak)
and run:
```
flatpak install --user naturtag.flatpak
flatpak run org.pyinat.naturtag
```
:::

:::{tab-item} macOS
Download
[naturtag.dmg](https://github.com/pyinat/naturtag/releases/latest/download/naturtag.dmg),
double-click the file, and drag to Applications to install.

If you see a Gatekeeper message _"naturtag is damaged and can't be opened"_, run the following command to remove the quarantine flag:
```sh
xattr -dr com.apple.quarantine /Applications/naturtag.app
```
This is required because the app is not signed with a ($100/yr) Apple Developer ID certificate.
:::

:::{tab-item} Windows
A Windows installer is available here:
[naturtag-installer.exe](https://github.com/pyinat/naturtag/releases/latest/download/naturtag-installer.exe)

If you see a Microsoft Defender message _"SmartScreen prevented an unrecognized app from starting..."_,
click **More info > Run anyway**. This is required because the app is not signed with a (paid) code signing certificate.
:::

::::


## Python package
You can also use naturtag as a {ref}`plain python library <library>`, if you prefer:
* First, [install python 3.13](https://www.python.org/downloads/) if you don't have it yet.
* It's recommended to install into a [virtual environment](https://docs.python.org/3/library/venv.html).
* Install with `pip`:
    ```
    pip install naturtag
    ```
* Or use [`uv`](https://docs.astral.sh/uv/) to install as a CLI tool (no manual python installation or virtualenv setup required):
    ```
    uv tool install naturtag
    ```

```{warning}
The PyPI package is suitable for using the library and CLI; for the desktop application, it is highly
recommended to use one of the platform-specific builds above.
```
