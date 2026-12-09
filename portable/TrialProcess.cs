using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

// A suspended start makes the job own the child and its WebView processes
// before Python can open or migrate a database.
internal sealed class TrialProcess : IDisposable
{
    private IntPtr job;
    private IntPtr process;

    internal TrialProcess(string root)
    {
        job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero)
            throw new Win32Exception();
        try
        {
            SetKillOnClose(true);
            string executable = Path.Combine(root, @"runtime\TolmachEX.Desktop.exe");
            var start = new StartupInfo();
            start.Size = Marshal.SizeOf(typeof(StartupInfo));
            ProcessInfo child;
            var command = new StringBuilder("\"" + executable + "\" runtime\\app\\desktop.py --update-trial");
            if (!CreateProcess(executable, command, IntPtr.Zero, IntPtr.Zero, false,
                    0x08000004, IntPtr.Zero, root, ref start, out child))
                throw new Win32Exception();
            process = child.Process;
            try
            {
                if (!AssignProcessToJobObject(job, process) || ResumeThread(child.Thread) == uint.MaxValue)
                    throw new Win32Exception();
            }
            finally { CloseHandle(child.Thread); }
        }
        catch
        {
            if (process != IntPtr.Zero)
                TerminateProcess(process, 1);
            Dispose();
            throw;
        }
    }

    internal bool Running { get { return WaitForSingleObject(process, 0) == 258; } }

    internal void KeepRunning()
    {
        SetKillOnClose(false);
    }

    private void SetKillOnClose(bool enabled)
    {
        var limits = new ExtendedLimit();
        limits.Basic.Flags = enabled ? 0x2000u : 0u; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (!SetInformationJobObject(job, 9, ref limits, (uint)Marshal.SizeOf(typeof(ExtendedLimit))))
            throw new Win32Exception();
    }

    public void Dispose()
    {
        if (job != IntPtr.Zero)
        {
            CloseHandle(job);
            job = IntPtr.Zero;
        }
        if (process != IntPtr.Zero)
        {
            CloseHandle(process);
            process = IntPtr.Zero;
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct BasicLimit
    {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcesses;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedLimit
    {
        public BasicLimit Basic;
        public ulong ReadOperations, WriteOperations, OtherOperations, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct StartupInfo
    {
        public int Size;
        public IntPtr Reserved, Desktop, Title;
        public int X, Y, XSize, YSize, XCount, YCount, Fill, Flags;
        public short Show, ReservedSize;
        public IntPtr ReservedData, Input, Output, Error;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInfo
    {
        public IntPtr Process, Thread;
        public uint ProcessId, ThreadId;
    }

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr job, int type, ref ExtendedLimit data, uint length);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcess(string app, StringBuilder command, IntPtr process, IntPtr thread,
        bool inherit, uint flags, IntPtr environment, string directory, ref StartupInfo startup, out ProcessInfo child);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(IntPtr process, uint code);
    [DllImport("kernel32.dll")]
    private static extern uint WaitForSingleObject(IntPtr handle, uint timeout);
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);
}
