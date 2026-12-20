// Copyright 2026 Vlad Kolmogorov
// SPDX-License-Identifier: Apache-2.0
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("CakeCam")]
[assembly: AssemblyProduct("CakeCam")]
[assembly: AssemblyCopyright("\u00A9 2026 Vlad Kolmogorov")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]
[assembly: AssemblyInformationalVersion("1.0.0")]

internal static class Launcher
{
    [STAThread]
    static void Main()
    {
        var root = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            var info = new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"),
                "-B \"" + Path.Combine(root, "start.pyw") + "\"");
            info.WorkingDirectory = root;
            info.UseShellExecute = false;
            using (var app = Process.Start(info))
                app.WaitForExit();
        }
        catch (Exception)
        {
            MessageBox.Show("CakeCam could not start. Uninstall CakeCam and run CakeCam Setup again.",
                "CakeCam", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
