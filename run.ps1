# Launcher for go2rtc, filebrowser, and the API server.
#
# uvicorn --reload spawns a separate worker subprocess to run the actual
# server; on Windows that worker doesn't reliably receive Ctrl+C or
# window-close signals, so it can survive after this window is gone
# (https://github.com/encode/uvicorn/issues, well-known Windows quirk).
#
# Fix: put this process in a Job Object with KILL_ON_JOB_CLOSE. Every
# process spawned from here (go2rtc, filebrowser, python, and uvicorn's
# reload worker in turn) automatically joins the same job. The moment this
# process's handle to the job is closed — for ANY reason, clean exit,
# Ctrl+C, the window's X button, or a Task Manager kill — Windows
# force-terminates everything still in the job. No graceful shutdown or
# signal delivery required.

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

Add-Type -Namespace Win32 -Name JobObject -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool SetInformationJobObject(IntPtr hJob, int JobObjectInfoClass, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

[DllImport("kernel32.dll", SetLastError = true)]
public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);
'@

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

[StructLayout(LayoutKind.Sequential)]
public struct JOBOBJECT_BASIC_LIMIT_INFORMATION {
    public Int64  PerProcessUserTimeLimit;
    public Int64  PerJobUserTimeLimit;
    public UInt32 LimitFlags;
    public UIntPtr MinimumWorkingSetSize;
    public UIntPtr MaximumWorkingSetSize;
    public UInt32 ActiveProcessLimit;
    public UIntPtr Affinity;
    public UInt32 PriorityClass;
    public UInt32 SchedulingClass;
}

[StructLayout(LayoutKind.Sequential)]
public struct IO_COUNTERS {
    public UInt64 ReadOperationCount;
    public UInt64 WriteOperationCount;
    public UInt64 OtherOperationCount;
    public UInt64 ReadTransferCount;
    public UInt64 WriteTransferCount;
    public UInt64 OtherTransferCount;
}

[StructLayout(LayoutKind.Sequential)]
public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION {
    public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
    public IO_COUNTERS IoInfo;
    public UIntPtr ProcessMemoryLimit;
    public UIntPtr JobMemoryLimit;
    public UIntPtr PeakProcessMemoryUsed;
    public UIntPtr PeakJobMemoryUsed;
}
'@

$JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
$JobObjectExtendedLimitInformation  = 9

$job = [Win32.JobObject]::CreateJobObject([IntPtr]::Zero, $null)
if ($job -eq [IntPtr]::Zero) { throw "CreateJobObject failed" }

$info = New-Object JOBOBJECT_EXTENDED_LIMIT_INFORMATION
$info.BasicLimitInformation.LimitFlags = $JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

$size = [System.Runtime.InteropServices.Marshal]::SizeOf($info)
$ptr  = [System.Runtime.InteropServices.Marshal]::AllocHGlobal($size)
try {
    [System.Runtime.InteropServices.Marshal]::StructureToPtr($info, $ptr, $false)
    if (-not [Win32.JobObject]::SetInformationJobObject($job, $JobObjectExtendedLimitInformation, $ptr, $size)) {
        throw "SetInformationJobObject failed"
    }
} finally {
    [System.Runtime.InteropServices.Marshal]::FreeHGlobal($ptr)
}

$self = Get-Process -Id $PID
if (-not [Win32.JobObject]::AssignProcessToJobObject($job, $self.Handle)) {
    throw "AssignProcessToJobObject failed"
}

Start-Process -FilePath "$root\deploy\go2rtc.exe" -ArgumentList '-config', 'go2rtc.yaml' -WorkingDirectory "$root\deploy"
Start-Process -FilePath "$root\deploy\filebrowser.exe" -ArgumentList '-c', 'filebrowser.local.yaml' -WorkingDirectory "$root\deploy"

& "$root\.venv\Scripts\python.exe" -m uvicorn api.main:app --reload --no-server-header
