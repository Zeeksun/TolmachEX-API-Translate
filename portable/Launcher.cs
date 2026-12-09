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
                    dialog.Description = "Выберите папку прежней версии TolmachEX";
                    dialog.ShowNewFolderButton = false;
                    if (dialog.ShowDialog() != DialogResult.OK)
                        return;
                    arguments += " --import-legacy \"" + Path.Combine(dialog.SelectedPath, ".") + "\"";
                }
            }
            var start = new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"), arguments);
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            using (var child = Process.Start(start))
            {
                child.WaitForExit();
                if (child.ExitCode != 0)
                    throw new InvalidOperationException("Сбой встроенного Python. Проверьте logs\\desktop.log.");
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
            MessageBox.Show("Не удалось запустить TolmachEX. Проверьте, что архив распакован полностью в папку с правом записи.\n\n"
                + error.Message, "TolmachEX", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
