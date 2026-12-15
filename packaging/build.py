"""Build a portable Windows x64 archive with Python, uv and Go."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

here = Path(__file__).resolve().parent
repo = here.parent
name = 'MimariAtolyesi-1.0.7-Windows-x64'
with tempfile.TemporaryDirectory() as temp:
    base = Path(temp)
    folder = base / name
    runtime = folder / 'runtime'
    archive = base / 'python.zip'
    urllib.request.urlretrieve('https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip', archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3':
        raise ValueError('Unexpected Python distribution')
    with zipfile.ZipFile(archive) as z:
        z.extractall(runtime)
    (runtime/'python312._pth').write_bytes(b'python312.zip\r\n.\r\nLib\\site-packages\r\n')
    packages = runtime/'Lib/site-packages'
    subprocess.run(['uv','pip','install','--target',packages,'--python-platform','x86_64-pc-windows-msvc',
                    '--python-version','3.12','--only-binary',':all:','--no-deps','-r',here/'windows.lock'],check=True)
    for sub in ('bin','Scripts'):
        if (packages/sub).exists():
            shutil.rmtree(packages/sub)
    (packages/'.lock').unlink(missing_ok=True)
    for pattern in ('app/*.py','run_workbench.py','web/dist/index.html','web/dist/assets/*',
                    'profiles/*.json','examples/*.txt','evaluation/cases/dev_01.txt','evaluation/cases/dev_01.fixture.json'):
        for path in repo.glob(pattern):
            dest = runtime/path.relative_to(repo)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dest)
    shutil.copy(here/'Kullanim-Kilavuzu-1.0.7.html',folder)
    subprocess.run(['go','build','-trimpath','-ldflags=-s -w','-o',folder/'MimariAtolyesi.exe',here/'launcher.go'],
                   env=dict(os.environ,GOOS='windows',GOARCH='amd64',CGO_ENABLED='0'),check=True)
    goroot = subprocess.check_output(['go','env','GOROOT'],text=True).strip()
    shutil.copyfile(Path(goroot)/'LICENSE',runtime/'Go-LICENSE.txt')
    print(shutil.make_archive(name,'zip',base,name))
