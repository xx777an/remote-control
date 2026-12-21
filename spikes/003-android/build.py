"""Build the disposable Android probe with a project-local SDK and JDK."""
import hashlib
import os
from pathlib import Path
import subprocess
import zipfile

os.chdir(Path(__file__).resolve().parent)
tools = Path('.tools')
out = Path('out')
out.mkdir(exist_ok=True)
for name, expected in {'platform.zip': '0bb560a90a7a2cbd0dd8348224d518b638fe7949', 'build.zip': 'af059bb67cf7786f45ee0db85e2d24985df1b4b6'}.items():
    with (tools / name).open('rb') as fp:
        if hashlib.file_digest(fp, 'sha1').hexdigest() != expected:
            raise RuntimeError(f'Unexpected SDK archive: {name}')
for name in ('jdk.zip', 'platform.zip', 'build.zip', 'webrtc.aar'):
    dest = tools / name.replace('.', '-')
    if not (dest / '.complete').exists():
        with zipfile.ZipFile(tools / name) as archive:
            archive.extractall(dest)
        (dest / '.complete').touch()
jdk = next((tools / 'jdk-zip').glob('jdk-*')).resolve()
kit = tools / 'build-zip/android-15'
platform = tools / 'platform-zip/android-35/android.jar'
webrtc = tools / 'webrtc-aar/classes.jar'
ws = tools / 'ws.jar'
os.environ['JAVA_HOME'] = str(jdk)
os.environ['PATH'] = str(jdk / 'bin') + os.pathsep + os.environ['PATH']

def run(*args):
    subprocess.run([str(x) for x in args], check=True)

classes = out / 'classes'
classes.mkdir(exist_ok=True)
run(jdk/'bin/javac.exe', '--release', '8', '-encoding', 'UTF-8', '-cp', os.pathsep.join(map(str, (platform,webrtc,ws))), '-d', classes, 'MainActivity.java')
with zipfile.ZipFile(out/'app.jar', 'w') as archive:
    for p in classes.rglob('*.class'):
        archive.write(p, p.relative_to(classes).as_posix())
run(jdk/'bin/java.exe', '-cp', kit/'lib/d8.jar', 'com.android.tools.r8.D8', '--min-api', '26', '--lib', platform, '--output', out, out/'app.jar', webrtc, ws)
run(kit/'aapt2.exe', 'link', '-I', platform, '--manifest', 'AndroidManifest.xml', '-o', out/'unsigned.apk')
with zipfile.ZipFile(out/'unsigned.apk', 'a', compression=zipfile.ZIP_STORED) as archive:
    for dex in out.glob('classes*.dex'):
        archive.write(dex, dex.name)
    for abi in ('arm64-v8a','x86_64'):
        archive.write(tools/f'webrtc-aar/jni/{abi}/libjingle_peerconnection_so.so', f'lib/{abi}/libjingle_peerconnection_so.so')
run(kit/'zipalign.exe', '-P', '16', '-f', '4', out/'unsigned.apk', out/'aligned.apk')
key = tools/'probe-debug.keystore'
if not key.exists():
    run(jdk/'bin/keytool.exe', '-genkeypair', '-keystore', key, '-storepass', 'android', '-keypass', 'android', '-alias', 'probe-debug', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '365', '-dname', 'CN=Disposable Android Debug Probe')
apk = out/'remote-probe-debug.apk'
run(jdk/'bin/java.exe', '-jar', kit/'lib/apksigner.jar', 'sign', '--ks', key, '--ks-pass', 'pass:android', '--out', apk, out/'aligned.apk')
run(jdk/'bin/java.exe', '-jar', kit/'lib/apksigner.jar', 'verify', '--verbose', apk)
run(kit/'zipalign.exe', '-c', '-P', '16', '4', apk)
run(kit/'aapt2.exe', 'dump', 'badging', apk)
with apk.open('rb') as fp:
    print('SHA256', hashlib.file_digest(fp,'sha256').hexdigest())
