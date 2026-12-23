using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

internal sealed class UpdateWorker
{
    // Keep this allowlist in sync with PROGRAM_FILES in updates.py. Anything
    // outside it and runtime stays in place, including unknown root files.
    private static readonly string[] ProgramFiles = {
        "Import Legacy Data.exe", "PORTABLE.md", "LICENSE", "DISCLAIMER.md",
        "THIRD-PARTY-NOTICES.txt", "SOURCE.zip", "TolmachEX.exe"
    };
    // Workflow settings and their encrypted credentials stay in config. The
    // trial desktop opens that database read-only until the update commits.
    private static readonly string[] MigratableFiles = {
        @"config\preferences.json", @"config\window.json",
        @"data\translations.db", @"data\translations.db-wal", @"data\translations.db-shm",
        @"data\translations.db-journal", @"data\cache.db", @"data\cache.db-wal",
        @"data\cache.db-shm", @"data\cache.db-journal"
    };

    private readonly UpdatePaths paths;
    private readonly string stage, backup, runtime;

    private UpdateWorker(string root)
    {
        paths = new UpdatePaths(root);
        stage = paths.Marker("stage");
        backup = paths.Marker("backup");
        runtime = Path.Combine(root, "runtime");
    }

    [STAThread]
    private static void Main()
    {
        string root = Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/')).FullName;
        var worker = new UpdateWorker(root);
        try
        {
            worker.paths.EnsureTemp();
            bool restart;
            using (worker.WaitForLock(worker.paths.LaunchLock))
            {
                worker.paths.CheckPaths();
                if (!File.Exists(worker.paths.Marker("apply")))
                    return;
                restart = worker.Apply();
            }
            if (restart)
                using (worker.paths.Start(Path.Combine(root, "TolmachEX.exe"))) { }
        }
        catch (Exception error)
        {
            worker.Log(error);
            var direction = Launcher.ReadLanguage(root) == "ar"
                ? MessageBoxOptions.RightAlign | MessageBoxOptions.RtlReading : 0;
            MessageBox.Show(Launcher.Text(root, "update.recovery_failed",
                    "TolmachEX could not recover the update. Close programs using its files and open TolmachEX again."),
                "TolmachEX", MessageBoxButtons.OK, MessageBoxIcon.Error, MessageBoxDefaultButton.Button1, direction);
        }
    }

    private bool Apply()
    {
        if (File.Exists(paths.Marker("committed")) || File.Exists(paths.Marker("restored")))
        {
            Finish();
            return true;
        }

        try
        {
            using (WaitForLock(LockDesktop))
            {
                // A previous worker left an unfinished transaction. Even if
                // its last rename succeeded, restore the previous release.
                if (File.Exists(paths.Marker("started")))
                {
                    RollBack();
                    return true;
                }
                Touch(paths.Marker("started"));
                Snapshot();
                SwitchProgram();
                Touch(paths.Marker("trial"));
            }
            using (var child = new TrialProcess(paths.Root))
            {
                var elapsed = Stopwatch.StartNew();
                while (child.Running && !File.Exists(paths.Marker("boot-ok"))
                        && elapsed.Elapsed < TimeSpan.FromSeconds(90))
                    Thread.Sleep(125);
                if (!child.Running || !File.Exists(paths.Marker("boot-ok")))
                    throw new InvalidOperationException("The new desktop did not confirm a healthy startup.");
                Touch(paths.Marker("committed"));
                child.KeepRunning();
            }
        }
        catch (Exception error)
        {
            Log(error);
            if (File.Exists(paths.Marker("committed")))
            {
                using (WaitForLock(LockDesktop)) { Finish(); }
                return true;
            }
            using (WaitForLock(LockDesktop)) { RollBack(); }
            return true;
        }
        // Cleanup failure cannot turn a confirmed installation into a rollback.
        try { Finish(); }
        catch (Exception error) { Log(error); }
        return false;
    }

    private void Snapshot()
    {
        UpdatePaths.RejectLink(runtime);
        UpdatePaths.RejectLink(stage);
        UpdatePaths.RejectLink(backup);
        UpdatePaths.RejectLink(Path.Combine(stage, "runtime"));
        UpdatePaths.RejectLink(Path.Combine(paths.Root, "config"));
        UpdatePaths.RejectLink(Path.Combine(paths.Root, "data"));
        long bytes = 16 * 1024 * 1024;
        var files = new List<string>(ProgramFiles);
        files.AddRange(MigratableFiles);
        foreach (string relative in files)
        {
            string file = Path.Combine(paths.Root, relative);
            UpdatePaths.RejectLink(file);
            if (Directory.Exists(file))
                throw new IOException("A directory occupies a managed file: " + file);
            if (File.Exists(file))
                bytes = checked(bytes + new FileInfo(file).Length);
        }
        if (new DriveInfo(Path.GetPathRoot(paths.Root)).AvailableFreeSpace < bytes)
            throw new IOException("Insufficient disk space for the update backup.");
        Directory.CreateDirectory(backup);
        foreach (string relative in files)
        {
            string file = Path.Combine(paths.Root, relative);
            if (File.Exists(file))
                Copy(file, Path.Combine(backup, relative));
        }
        Touch(paths.Marker("snapshot"));
    }

    private void SwitchProgram()
    {
        Directory.Move(runtime, Path.Combine(backup, "runtime"));
        Directory.Move(Path.Combine(stage, "runtime"), runtime);
        foreach (string relative in ProgramFiles)
        {
            string source = Path.Combine(stage, relative), target = Path.Combine(paths.Root, relative);
            UpdatePaths.RejectLink(source);
            UpdatePaths.Retry(() => Replace(source, target));
        }
    }

    private void RollBack()
    {
        if (File.Exists(paths.Marker("snapshot")))
        {
            string oldRuntime = Path.Combine(backup, "runtime");
            string discarded = paths.Marker("discarded-runtime");
            UpdatePaths.RejectLink(oldRuntime);
            UpdatePaths.RejectLink(runtime);
            if (Directory.Exists(oldRuntime))
            {
                if (Directory.Exists(runtime))
                    UpdatePaths.Retry(() => Directory.Move(runtime, discarded));
                UpdatePaths.Retry(() => Directory.Move(oldRuntime, runtime));
            }
            foreach (string relative in ProgramFiles)
            {
                // Unmoved staged files left their originals untouched.
                if (!File.Exists(Path.Combine(stage, relative)))
                    Restore(relative);
            }
            if (File.Exists(paths.Marker("trial")))
                foreach (string relative in MigratableFiles)
                    Restore(relative);
        }
        Touch(Path.Combine(paths.Temp, "update-rolled-back"));
        Touch(paths.Marker("restored"));
        Finish();
    }

    private void Restore(string relative)
    {
        string source = Path.Combine(backup, relative), target = Path.Combine(paths.Root, relative);
        string pending = paths.Marker("restore-file");
        UpdatePaths.RejectLink(source);
        UpdatePaths.RejectLink(target);
        UpdatePaths.RejectLink(pending);
        if (File.Exists(source))
        {
            Copy(source, pending, true);
            UpdatePaths.Retry(() => Replace(pending, target));
        }
        else
            UpdatePaths.Retry(() => File.Delete(target));
    }

    private static void Copy(string source, string destination, bool overwrite = false)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(destination));
        File.Copy(source, destination, overwrite);
        using (var stream = new FileStream(destination, FileMode.Open, FileAccess.ReadWrite))
            stream.Flush(true);
    }

    private static void Replace(string source, string target)
    {
        if (File.Exists(target))
            File.Replace(source, target, null);
        else
            File.Move(source, target);
    }

    private static void Touch(string file)
    {
        UpdatePaths.RejectLink(file);
        using (var marker = new FileStream(file, FileMode.OpenOrCreate, FileAccess.Write))
            marker.Flush(true);
    }

    private void Finish()
    {
        // Detach the complete transaction before deleting any of its markers.
        // A longer name can put nested backup files over the .NET path limit.
        // Move refuses to overwrite a collision. Retry with a fresh name.
        string finished = null;
        UpdatePaths.Retry(() => {
            finished = Path.Combine(paths.Temp, Path.GetRandomFileName().Substring(0, "update".Length));
            Directory.Move(paths.Transaction, finished);
        });
        try { DeleteTree(finished); }
        catch (Exception error) { Log(error); }
    }

    private static void DeleteTree(string path)
    {
        FileAttributes attributes = File.GetAttributes(path);
        if ((attributes & FileAttributes.Directory) == 0)
        {
            if ((attributes & FileAttributes.ReadOnly) != 0 && (attributes & FileAttributes.ReparsePoint) == 0)
                File.SetAttributes(path, attributes & ~FileAttributes.ReadOnly);
            File.Delete(path);
            return;
        }
        if ((attributes & FileAttributes.ReparsePoint) == 0)
            foreach (string child in Directory.EnumerateFileSystemEntries(path))
                DeleteTree(child);
        Directory.Delete(path);
    }

    private FileStream LockDesktop()
    {
        string name = Path.Combine(paths.Root, ".tolmachex.lock");
        UpdatePaths.RejectLink(name);
        var stream = new FileStream(name, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.ReadWrite);
        try { stream.Lock(0, 1); return stream; }
        catch { stream.Dispose(); throw; }
    }

    private FileStream WaitForLock(Func<FileStream> acquire)
    {
        var elapsed = Stopwatch.StartNew();
        while (true)
        {
            try { return acquire(); }
            catch (IOException error)
            {
                int code = error.HResult & 0xFFFF;
                if ((code != 32 && code != 33) || elapsed.Elapsed > TimeSpan.FromSeconds(90))
                    throw;
                Thread.Sleep(125);
            }
        }
    }

    private void Log(Exception error)
    {
        try
        {
            Directory.CreateDirectory(Path.Combine(paths.Root, "logs"));
            File.AppendAllText(Path.Combine(paths.Root, @"logs\update.log"),
                DateTime.Now.ToString("s") + " " + error + Environment.NewLine);
        }
        catch (Exception) { }
    }
}
