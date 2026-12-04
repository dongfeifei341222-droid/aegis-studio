"""Create a local unsigned Windows desktop build, inventory and NSIS installer."""
from __future__ import annotations
import argparse
import hashlib
from importlib import metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.3.0'


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle,'sha256').hexdigest()


def build(skip_freeze=False):
    from scripts.build_release import _dependency_closure, _copy_license_evidence, _write_sbom
    output = ROOT/'dist'/'windows'
    output.mkdir(parents=True,exist_ok=True)
    if not skip_freeze:
        subprocess.run([sys.executable,'-m','PyInstaller','--noconfirm','--clean','--distpath',str(output),
                        '--workpath',str(ROOT/'dist'/'build-windows'),str(ROOT/'scripts'/'aegis_desktop.spec')],cwd=ROOT,check=True)
    portable = output/'AegisStudio'
    if not (portable/'AegisStudio.exe').is_file():
        raise RuntimeError('Frozen desktop executable is missing')
    dependencies = _dependency_closure()
    # Include GUI/runtime licenses and transitive dependencies actually bundled.
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    known = {canonicalize_name(item['name']) for item in dependencies}
    queue = ['pywebview','pythonnet','clr-loader','cffi','bottle','proxy-tools']
    from scripts.build_release import _license
    while queue:
        name = canonicalize_name(queue.pop(0))
        if name in known:
            continue
        dist = metadata.distribution(name)
        license_name, source = _license(dist)
        dependencies.append({'name':dist.metadata['Name'],'version':dist.version,'license':license_name,'licenseSource':source})
        known.add(name)
        for value in dist.requires or []:
            requirement = Requirement(value)
            if not requirement.marker or requirement.marker.evaluate():
                queue.append(requirement.name)
    _write_sbom(portable/'SBOM.cdx.json',dependencies)
    _copy_license_evidence(portable,dependencies)
    license_path = Path(sys.base_prefix)/'LICENSE.txt'
    if license_path.is_file():
        shutil.copy2(license_path,portable/'licenses'/'PYTHON-LICENSE.txt')
    shutil.copy2(ROOT/'NOTICE.md',portable/'NOTICE.md')
    shutil.copy2(ROOT/'docs'/'DESKTOP.md',portable/'DESKTOP.md')
    manifest = {'version':VERSION,'builtUtc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
                'signed':False,'packageType':'windows-onedir-alpha','files':[]}
    for path in sorted(portable.rglob('*')):
        if path.is_file() and path.name != 'desktop-manifest.json':
            relative = path.relative_to(portable).as_posix()
            if any(part.lower() in {'.env','.env.local','reports','exports','secrets.json'} for part in path.relative_to(portable).parts):
                raise RuntimeError('Private file found in desktop payload')
            manifest['files'].append({'path':relative,'bytes':path.stat().st_size,'sha256':digest(path)})
    (portable/'desktop-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    # Delete only files delivered by this installer; unknown install-dir files survive.
    files = sorted(p.relative_to(portable) for p in portable.rglob('*') if p.is_file())
    directories = sorted((p.relative_to(portable) for p in portable.rglob('*') if p.is_dir()),key=lambda p:len(p.parts),reverse=True)
    installer = output/f'AegisStudio-{VERSION}-setup.exe'
    nsi = output/'installer.nsi'
    delete = '\n'.join('  Delete "$INSTDIR\\'+str(p)+'"' for p in files)
    remove_dirs = '\n'.join('  RMDir "$INSTDIR\\'+str(p)+'"' for p in directories)
    nsi.write_text(f'''Unicode true
Name "Aegis Studio {VERSION} Alpha"
OutFile "{installer}"
InstallDir "$LOCALAPPDATA\\Programs\\AegisStudio"
RequestExecutionLevel user
SetCompressor zlib
ShowInstDetails show
ShowUninstDetails show
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles
Section "Aegis Studio"
  SetOutPath "$INSTDIR"
  File /r "{portable}\\*"
  WriteUninstaller "$INSTDIR\\Uninstall.exe"
  CreateDirectory "$SMPROGRAMS\\Aegis Studio"
  CreateShortcut "$SMPROGRAMS\\Aegis Studio\\Aegis Studio.lnk" "$INSTDIR\\AegisStudio.exe"
  CreateShortcut "$SMPROGRAMS\\Aegis Studio\\Uninstall.lnk" "$INSTDIR\\Uninstall.exe"
  WriteRegStr HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AegisStudio" "DisplayName" "Aegis Studio Alpha"
  WriteRegStr HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AegisStudio" "DisplayVersion" "{VERSION}"
  WriteRegStr HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AegisStudio" "UninstallString" '$\\"$INSTDIR\\Uninstall.exe$\\"'
SectionEnd
Section "Uninstall"
{delete}
{remove_dirs}
  Delete "$INSTDIR\\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\\Aegis Studio\\Aegis Studio.lnk"
  Delete "$SMPROGRAMS\\Aegis Studio\\Uninstall.lnk"
  RMDir "$SMPROGRAMS\\Aegis Studio"
  DeleteRegKey HKCU "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\AegisStudio"
SectionEnd
''',encoding='utf-8-sig')
    nsis = Path('C:/Program Files (x86)/NSIS/makensis.exe')
    if not nsis.is_file():
        raise RuntimeError('Portable build is ready; install NSIS 3 to build the installer')
    subprocess.run([str(nsis),str(nsi)],cwd=ROOT,check=True)
    summary = {'portable':str(portable),'installer':str(installer),'installerSha256':digest(installer),
               'fileCount':len(files),'bytes':sum(f['bytes'] for f in manifest['files']), 'signed':False,
               'pythonBundled':True,'kernelBundled':True,'externalRuntime':'Microsoft Edge WebView2'}
    (output/'desktop-build.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,indent=2))


if __name__ == '__main__':
    sys.path.insert(0,str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skip-freeze',action='store_true')
    args = parser.parse_args()
    build(args.skip_freeze)
