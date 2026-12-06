from pathlib import Path

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'bleclient.py')],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / 'pixelpulse' / 'assets' / 'pixels.json'), 'pixelpulse/assets'),
           (str(root / 'pixelpulse' / 'assets' / 'heart_rate_colors.json'), 'pixelpulse/assets'),
           (str(root / 'tools' / 'generated' / 'licenses'), 'licenses')],
    hiddenimports=['bleak.backends.winrt.client', 'bleak.backends.winrt.scanner'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter','matplotlib','scipy','numpy','PySide6.QtWebEngineCore',
              'PySide6.QtWebEngineWidgets','PySide6.QtQml','PySide6.QtQuick'],
    noarchive=False,
    optimize=1,
)
# This app uses QWidget painting and local sockets. Qt's default hooks also
# collect unrelated PDF/virtual-keyboard plugins and their QML dependencies;
# omit those modules and keep the LGPL QtBase libraries actually used here.
qt_libraries = {'qt6core.dll', 'qt6gui.dll', 'qt6network.dll', 'qt6widgets.dll'}
def needed(entry):
    destination = entry[0].replace('\\', '/').casefold()
    basename = destination.rsplit('/', 1)[-1]
    if basename.startswith('qt6') and basename.endswith('.dll') and basename not in qt_libraries:
        return False
    if basename == 'opengl32sw.dll':
        return False
    if 'pyside6/plugins/' in destination and not any(
        part in destination for part in ('/platforms/', '/styles/')
    ):
        return False
    if 'pyside6/translations/' in destination:
        return False
    return True
a.binaries = [entry for entry in a.binaries if needed(entry)]
a.datas = [entry for entry in a.datas if needed(entry)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True,
    name='PixelPulse', debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=False,
    disable_windowed_traceback=False,
    icon=str(root / 'tools' / 'generated' / 'pixelpulse.ico'),
    version=str(root / 'tools' / 'desktop_version.txt'),
)
collect = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='PixelPulse')
