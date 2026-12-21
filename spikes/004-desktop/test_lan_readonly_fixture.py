"""xj-f -> 147 synthetic-only LAN preflight. No screen APIs, disk, or new listener."""
import base64
import gzip
import os
from pathlib import Path
import subprocess


W, H = 640, 360
RECEIVER = r'''
$ErrorActionPreference='Stop'
if ($env:COMPUTERNAME -ine '147kf-59') { exit 8 }
Add-Type -AssemblyName System.Drawing
$encoded=[Console]::ReadLine()
if ([string]::IsNullOrEmpty($encoded) -or $encoded.Length -gt 16384) { exit 5 }
$wire=[IO.MemoryStream]::new([Convert]::FromBase64String($encoded))
$inStream=[IO.Compression.GZipStream]::new($wire,[IO.Compression.CompressionMode]::Decompress)
$frame=[byte[]]::new(640*360*4)
try {
  foreach($want in @('ff0000ff','ff00ff00')) {

    $pos=0
    while($pos -lt $frame.Length) {
      $n=$inStream.Read($frame,$pos,$frame.Length-$pos)
      if($n -eq 0){exit 2}; $pos+=$n
    }
    $image=[Drawing.Bitmap]::new(640,360,[Drawing.Imaging.PixelFormat]::Format32bppRgb)
    try {
      $bits=$image.LockBits([Drawing.Rectangle]::new(0,0,640,360),[Drawing.Imaging.ImageLockMode]::WriteOnly,[Drawing.Imaging.PixelFormat]::Format32bppRgb)
      try {
        for($y=0;$y -lt 360;$y++) {
          [Runtime.InteropServices.Marshal]::Copy($frame,$y*2560,[IntPtr]::Add($bits.Scan0,$y*$bits.Stride),2560)
        }
      } finally { $image.UnlockBits($bits) }
      foreach($point in @(@(0,0),@(320,180),@(639,359))) {
        if($image.GetPixel($point[0],$point[1]).ToArgb().ToString('x8') -ne $want){exit 3}
      }
    } finally { $image.Dispose() }
    'FIXTURE_COLOR_OK '+$want
  }
  if($inStream.ReadByte() -ne 126){exit 4}
  'FIXTURE_END_OK'
} finally { [Array]::Clear($frame,0,$frame.Length); $inStream.Dispose(); $wire.Dispose() }
'''


def run_fixture(payload):
    remote = base64.b64encode(RECEIVER.encode('utf-16le')).decode('ascii')
    key = Path.home()/'.ssh'/'id_ed25519_147'
    ssh = Path(os.environ['WINDIR'])/'System32'/'OpenSSH'/'ssh.exe'
    command = [str(ssh), '-4', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
               '-o', 'StrictHostKeyChecking=yes', '-o', 'ProxyCommand=none', '-o',
               'ProxyJump=none', '-o', 'ConnectTimeout=5', '-i', str(key),
               'Administrator@192.168.6.3', 'powershell.exe', '-NoProfile',
               '-NonInteractive', '-EncodedCommand', remote]
    line = base64.b64encode(gzip.compress(payload)) + b'\n'
    assert len(line) <= 16384
    return subprocess.run(command, input=line, capture_output=True, timeout=12)


def main():
    if os.getenv('COMPUTERNAME', '').lower() != 'xj-f':
        raise SystemExit('This fixture must run on xj-f')
    blue = bytes((255, 0, 0, 255)) * (W*H)
    green = bytes((0, 255, 0, 255)) * (W*H)
    good = run_fixture(blue + green + b'~')
    assert good.returncode == 0, ('receiver', good.returncode, good.stderr.decode(errors='replace')[:500])
    assert good.stdout.decode('ascii').splitlines() == ['FIXTURE_COLOR_OK ff0000ff', 'FIXTURE_COLOR_OK ff00ff00', 'FIXTURE_END_OK']
    assert run_fixture(blue + green[:-1]).returncode == 2, 'short frame was not rejected'
    assert run_fixture(green + blue + b'~').returncode == 3, 'wrong order was not rejected'
    assert run_fixture(blue + green + b'!').returncode == 4, 'invalid terminator was not rejected'
    print('PASS 147 decoded two synthetic frames, rejected wrong order and bad terminator; no screen capture')


if __name__ == '__main__':
    main()
