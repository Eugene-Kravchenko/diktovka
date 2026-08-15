# Создаёт ярлык «Диктовка» с иконкой — на рабочем столе и рядом со скриптом.
#
# Ярлыки не хранятся в репозитории: внутри них абсолютные пути, у каждого
# компьютера свои. Поэтому ярлык создаётся здесь, уже на месте.
#
# Запуск: правой кнопкой по файлу -> «Выполнить с помощью PowerShell»

$ErrorActionPreference = "Stop"

$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$script = Join-Path $here "dictate.py"
$icon = Join-Path $here "icon.ico"

if (-not (Test-Path $script)) { throw "Рядом со скриптом нет dictate.py" }

$pythonw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pythonw) { throw "Python не найден. Установи Python 3.10+ и отметь 'Add to PATH'" }

# Windows считает закреплённый ярлык и запущенное окно одной программой,
# только если у них совпадает идентификатор приложения. Без этого на панели
# задач появятся две кнопки, а иконка потеряется.
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class AumSetter {
  [StructLayout(LayoutKind.Sequential)] public struct PROPERTYKEY { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Sequential)] public struct PROPVARIANT { public ushort vt; ushort r1, r2, r3; public IntPtr p; IntPtr p2; }
  [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPropertyStore {
    int GetCount(out uint c); int GetAt(uint i, out PROPERTYKEY k);
    int GetValue(ref PROPERTYKEY k, out PROPVARIANT v);
    int SetValue(ref PROPERTYKEY k, ref PROPVARIANT v); int Commit(); }
  [ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPersistFile {
    int GetClassID(out Guid id); [PreserveSig] int IsDirty();
    int Load([MarshalAs(UnmanagedType.LPWStr)] string f, uint mode);
    int Save([MarshalAs(UnmanagedType.LPWStr)] string f, [MarshalAs(UnmanagedType.Bool)] bool remember);
    int SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f);
    int GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string f); }
  [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class ShellLink { }
  public static void Set(string lnk, string appId) {
    object o = new ShellLink();
    ((IPersistFile)o).Load(lnk, 2);
    var key = new PROPERTYKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
    var pv = new PROPVARIANT { vt = 31, p = Marshal.StringToCoTaskMemUni(appId) };
    var ps = (IPropertyStore)o;
    ps.SetValue(ref key, ref pv); ps.Commit();
    ((IPersistFile)o).Save(lnk, true);
    Marshal.FreeCoTaskMem(pv.p); Marshal.ReleaseComObject(o); }
}
"@

foreach ($dir in @([Environment]::GetFolderPath('Desktop'), $here)) {
    $path = Join-Path $dir "Диктовка.lnk"
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($path)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = "`"$script`""
    $lnk.WorkingDirectory = $here
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = "Диктовка голосом в текст"
    $lnk.Save()
    [AumSetter]::Set($path, "istok.dictation")
    Write-Host "Создан ярлык: $path"
}

Write-Host ""
Write-Host "Готово. Чтобы закрепить на панели задач, перетащи ярлык на неё мышкой."
Write-Host "ВАЖНО: закрепляй именно ярлык, а не работающее окно —"
Write-Host "иначе Windows закрепит pythonw.exe и потеряет иконку."
