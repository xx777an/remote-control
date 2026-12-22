"""Build the native yuankong mobile (Android) client using the offline JDK/Android kit."""
import hashlib
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

os.chdir(Path(__file__).resolve().parent)
tools = Path('../../spikes/003-android/.tools').resolve()
out = Path('out')
out.mkdir(exist_ok=True)
for name in ('jdk.zip', 'platform.zip', 'build.zip'):
    dest = tools / name.replace('.', '-')
    if not (dest / '.complete').exists():
        with zipfile.ZipFile(tools / name) as archive:
            archive.extractall(dest)
        (dest / '.complete').touch()
jdk = next((tools / 'jdk-zip').glob('jdk-*')).resolve()
kit = tools / 'build-zip/android-15'
platform = tools / 'platform-zip/android-35/android.jar'
os.environ['JAVA_HOME'] = str(jdk)
os.environ['PATH'] = str(jdk / 'bin') + os.pathsep + os.environ['PATH']


def run(*args):
    subprocess.run([str(x) for x in args], check=True)


classes = out / 'classes'
shutil.rmtree(classes, ignore_errors=True)
classes.mkdir(exist_ok=True)
run(jdk / 'bin/javac.exe', '--release', '8', '-encoding', 'UTF-8', '-cp', str(platform), '-d', str(classes), 'MainActivity.java', 'AppLog.java', 'MobileFiles.java', 'MobileClipboard.java', 'MobileAudio.java', 'ExternalInput.java', 'WakeSupport.java', 'PrivacyLink.java', 'ClipboardFilesProvider.java')
jar = out / 'app.jar'
with zipfile.ZipFile(jar, 'w') as archive:
    for p in classes.rglob('*.class'):
        archive.write(p, p.relative_to(classes).as_posix())
for old in list(out.glob('classes*.dex')):
    old.unlink()
run(jdk / 'bin/java.exe', '-cp', str(kit / 'lib/d8.jar'), 'com.android.tools.r8.D8', '--min-api', '26', '--lib', str(platform), '--output', str(out), str(jar))
resflat = out / 'res.zip'
run(kit / 'aapt2.exe', 'compile', '--dir', 'res', '-o', str(resflat))
run(kit / 'aapt2.exe', 'link', '-I', str(platform), '--manifest', 'AndroidManifest.xml', '-R', str(resflat), '-o', str(out / 'unsigned.apk'))
with zipfile.ZipFile(out / 'unsigned.apk', 'a', compression=zipfile.ZIP_STORED) as archive:
    for dex in out.glob('classes*.dex'):
        archive.write(dex, dex.name)
run(kit / 'zipalign.exe', '-P', '16', '-f', '4', str(out / 'unsigned.apk'), str(out / 'aligned.apk'))
key = Path('yuankong.keystore')
if not key.exists():
    run(jdk / 'bin/keytool.exe', '-genkeypair', '-keystore', str(key), '-storepass', 'android', '-keypass', 'android',
        '-alias', 'yuankong', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '3650',
        '-dname', 'CN=yuankong mobile')
apk = out / 'yuankong-mobile-debug.apk'
run(jdk / 'bin/java.exe', '-jar', str(kit / 'lib/apksigner.jar'), 'sign', '--ks', str(key), '--ks-pass', 'pass:android',
    '--out', str(apk), str(out / 'aligned.apk'))
run(jdk / 'bin/java.exe', '-jar', str(kit / 'lib/apksigner.jar'), 'verify', '--verbose', str(apk))
run(kit / 'zipalign.exe', '-c', '-P', '16', '4', str(apk))
run(kit / 'aapt2.exe', 'dump', 'badging', str(apk))
with apk.open('rb') as fp:
    print('SHA256', hashlib.file_digest(fp, 'sha256').hexdigest())
