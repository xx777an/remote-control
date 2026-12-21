# Read the console Explorer token only; no policy/desktop changes.
$ErrorActionPreference='Stop'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class QaToken {
 [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr OpenProcess(uint access,bool inherit,int pid);
 [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
 [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
 [DllImport("advapi32.dll",SetLastError=true)] static extern bool OpenProcessToken(IntPtr h,uint want,out IntPtr token);
 [DllImport("advapi32.dll",SetLastError=true)] static extern bool GetTokenInformation(IntPtr t,int kind,IntPtr buf,int capacity,out int len);
 [DllImport("advapi32.dll")] static extern IntPtr GetSidSubAuthorityCount(IntPtr sid);
 [DllImport("advapi32.dll")] static extern IntPtr GetSidSubAuthority(IntPtr sid,uint part);
 public static int Integrity(int pid) {
  var p=OpenProcess(0x1000,false,pid);
  if(p==IntPtr.Zero)return -1;
  IntPtr token;
  try{
   if(!OpenProcessToken(p,8,out token))return -2;
   try{
    int size;GetTokenInformation(token,25,IntPtr.Zero,0,out size);
    if(size<16||size>4096)return -3;
    var data=Marshal.AllocHGlobal(size);
    try{
     if(!GetTokenInformation(token,25,data,size,out size))return -4;
     var sid=Marshal.ReadIntPtr(data);
     return Marshal.ReadInt32(GetSidSubAuthority(sid,(uint)(Marshal.ReadByte(GetSidSubAuthorityCount(sid))-1)));
    }finally{Marshal.FreeHGlobal(data);}
   }finally{CloseHandle(token);}
  }finally{CloseHandle(p);}
 }
}
'@
$session=[QaToken]::WTSGetActiveConsoleSessionId()
$xp=@(Get-Process -Name explorer -ErrorAction SilentlyContinue | Where-Object {$_.SessionId -eq $session -and $_.Path -ieq (Join-Path $env:WINDIR 'explorer.exe')})
if (!$xp.Count) {throw 'no Explorer in active console'}
'console=' + $session + ' explorer_integrity=' + (($xp | ForEach-Object {[QaToken]::Integrity($_.Id)}) -join ',')
