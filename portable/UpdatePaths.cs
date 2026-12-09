using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

internal sealed class UpdatePaths
{
    internal readonly string Root;
    internal readonly string Temp;
    internal readonly string Transaction;

    internal UpdatePaths(string root)
    {
        Root = root;
        Temp = Path.Combine(root, "temp");
        Transaction = Path.Combine(Temp, "update");
    }

    internal string Marker(string name) { return Path.Combine(Transaction, name); }
    internal string Worker { get { return Path.Combine(Temp, "update-worker.exe"); } }

    internal void CheckPaths()
    {
        RejectLink(Temp);
        RejectLink(Transaction);
    }

    internal void EnsureTemp()
    {
        Directory.CreateDirectory(Temp);
        RejectLink(Temp);
    }

    internal FileStream LaunchLock()
    {
        string name = Path.Combine(Root, ".tolmachex-launch.lock");
        RejectLink(name);
        return new FileStream(name, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
    }

    internal void StartRecovery()
    {
        RejectLink(Worker);
        using (Start(Worker)) { }
    }

    internal Process Start(string executable)
    {
        return Process.Start(new ProcessStartInfo(executable) {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true
        });
    }

    internal static void RejectLink(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new InvalidDataException("Unexpected reparse point: " + path);
        }
        catch (FileNotFoundException) { }
        catch (DirectoryNotFoundException) { }
    }

    internal static void Retry(Action action)
    {
        // Shell and antivirus handles may outlive the main process briefly.
        for (int attempt = 0; ; attempt++)
        {
            try { action(); return; }
            catch (IOException) { if (attempt == 12) throw; }
            catch (UnauthorizedAccessException) { if (attempt == 12) throw; }
            Thread.Sleep(125);
        }
    }
}
