using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static void Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            string arguments = @"runtime\app\desktop.py";
            bool importData = Path.GetFileNameWithoutExtension(Application.ExecutablePath) == "Import Legacy Data";
            if (importData || (args.Length == 1 && args[0] == "--import-legacy"))
            {
                using (var dialog = new FolderBrowserDialog())
                {
                    dialog.Description = "Select the folder of your previous TolmachEX installation";
                    dialog.ShowNewFolderButton = false;
                    if (dialog.ShowDialog() != DialogResult.OK)
                        return;
                    arguments += " --import-legacy \"" + Path.Combine(dialog.SelectedPath, ".") + "\"";
                }
            }
            var start = new ProcessStartInfo(Path.Combine(root, @"runtime\TolmachEX.Desktop.exe"), arguments);
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            using (var child = Process.Start(start))
            {
                child.WaitForExit();
                if (child.ExitCode != 0)
                    throw new InvalidOperationException("Embedded Python stopped unexpectedly. See logs\\desktop.log.");
            }
        }
        catch (Exception error)
        {
            try
            {
                Directory.CreateDirectory(Path.Combine(root, "logs"));
                File.AppendAllText(Path.Combine(root, @"logs\desktop.log"),
                    DateTime.Now.ToString("s") + " " + error + Environment.NewLine);
            }
            catch (Exception) { }
            MessageBox.Show("Could not start TolmachEX. Make sure the full archive was extracted to a writable folder.\n\n"
                + error.Message, "TolmachEX", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
