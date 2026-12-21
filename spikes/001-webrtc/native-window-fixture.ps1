# Local-only fixture helpers. Accept only WinForms controls owned by this process.
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class FixtureWin32 {
    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool PrintWindow(IntPtr window, IntPtr dc, uint flags);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    public static extern IntPtr SendMessageW(IntPtr window, uint msg, IntPtr wp, IntPtr lp);
}
'@

function Get-FixtureBitmap([Windows.Forms.Form]$Form) {
    if (!$Form.Visible -or $Form.IsDisposed) { throw 'Fixture is not visible' }
    $bitmap = New-Object Drawing.Bitmap($Form.ClientSize.Width, $Form.ClientSize.Height)
    try {
        $graphics = [Drawing.Graphics]::FromImage($bitmap)
        try {
            $dc = $graphics.GetHdc()
            try {
                if (![FixtureWin32]::PrintWindow($Form.Handle, $dc, 1)) { throw 'PrintWindow failed' }
            } finally { $graphics.ReleaseHdc($dc) }
        } finally { $graphics.Dispose() }
        return $bitmap
    } catch { $bitmap.Dispose(); throw }
}

function Get-FixturePixel([Windows.Forms.Form]$Form) {
    $bitmap = Get-FixtureBitmap $Form
    try { return $bitmap.GetPixel($bitmap.Width - 8, $bitmap.Height - 8) }
    finally { $bitmap.Dispose() }
}

function Invoke-FixtureClick([Windows.Forms.Form]$Form, [Windows.Forms.Button]$Button) {
    if (!$Form.Visible -or $Button.FindForm() -ne $Form -or !$Button.Enabled) { throw 'Invalid fixture button' }
    $point = [IntPtr]((5 -shl 16) -bor 5)
    [void][FixtureWin32]::SendMessageW($Button.Handle, 0x0201, [IntPtr]1, $point)
    [void][FixtureWin32]::SendMessageW($Button.Handle, 0x0202, [IntPtr]::Zero, $point)
}

function Invoke-FixtureChar([Windows.Forms.Form]$Form, [Windows.Forms.TextBox]$Edit, [char]$Character) {
    if (!$Form.Visible -or $Edit.FindForm() -ne $Form -or !$Edit.Enabled -or $Edit.ReadOnly) { throw 'Invalid fixture editor' }
    [void][FixtureWin32]::SendMessageW($Edit.Handle, 0x0102, [IntPtr][int]$Character, [IntPtr]1)
}
