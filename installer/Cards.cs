// Copyright 2026 Vlad Kolmogorov
// SPDX-License-Identifier: Apache-2.0
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Drawing.Imaging;
using System.IO;

// Render the four button states at build time, without adding a UI dependency to Setup.
internal static class Cards
{
    static Color RGB(string hex) { return ColorTranslator.FromHtml("#" + hex); }

    static GraphicsPath Box(float x, float y, float w, float h, float r)
    {
        var path = new GraphicsPath();
        float d = r * 2;
        path.AddArc(x, y, d, d, 180, 90);
        path.AddArc(x + w - d, y, d, d, 270, 90);
        path.AddArc(x + w - d, y + h - d, d, d, 0, 90);
        path.AddArc(x, y + h - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    static void Label(Graphics g, string text, float y, float size, string color, bool bold)
    {
        using (var font = new Font(bold ? "Segoe UI Semibold" : "Segoe UI", size, GraphicsUnit.Pixel))
        using (var brush = new SolidBrush(RGB(color)))
            g.DrawString(text, font, brush, 20, y, StringFormat.GenericTypographic);
    }

    static void Draw(string dir, bool full, bool active)
    {
        using (var image = new Bitmap(828, 450))
        using (var g = Graphics.FromImage(image))
        using (var box = Box(1, 1, 274, 148, 14))
        using (var fill = new SolidBrush(RGB(active ? "163457" : "17263B")))
        using (var outline = new Pen(RGB(active ? "409FFF" : "384B64"), active ? 2f : 1.25f))
        using (var line = new Pen(RGB("61B4FF"), 2))
        {
            g.ScaleTransform(3, 3);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
            g.FillPath(fill, box);
            g.DrawPath(outline, box);
            line.StartCap = line.EndCap = LineCap.Round;
            if (full)
            {
                using (var edge = Box(21, 23, 35, 20, 3)) g.DrawPath(line, edge);
                g.DrawEllipse(line, 26, 28, 10, 10);
                g.DrawEllipse(line, 41, 28, 10, 10);
                g.DrawLine(line, 21, 19, 21, 46);
                g.DrawLine(line, 28, 46, 43, 46);
            }
            else
            {
                using (var edge = Box(24, 22, 22, 22, 4)) g.DrawPath(line, edge);
                g.DrawRectangle(line, 30, 28, 10, 10);
                for (int i = 0; i < 3; i++)
                {
                    int x = 29 + i * 6, y = 27 + i * 6;
                    g.DrawLine(line, x, 19, x, 22);
                    g.DrawLine(line, x, 44, x, 47);
                    g.DrawLine(line, 21, y, 24, y);
                    g.DrawLine(line, 46, y, 49, y);
                }
            }
            if (active)
            {
                using (var blue = new SolidBrush(RGB("398FFF"))) g.FillEllipse(blue, 236, 19, 21, 21);
                line.Color = Color.White;
                g.DrawLines(line, new[] { new PointF(242, 30), new PointF(245, 33), new PointF(251, 26) });
            }
            else
            {
                line.Color = RGB("657C97");
                line.Width = 1.5f;
                g.DrawEllipse(line, 237, 20, 19, 19);
            }
            Label(g, full ? "Full" : "CPU Only", 57, 18, "F4F8FF", true);
            Label(g, full ? "ONNX and PyTorch (.pt)" : "ONNX with OpenVINO", 88, 15, "D0DFF1", false);
            Label(g, full ? "CUDA 12.8 support" : "No GPU required", 111, 15, "A6BBD4", false);
            image.Save(Path.Combine(dir, (full ? "full" : "cpu") + (active ? "-selected" : "") + ".png"), ImageFormat.Png);
        }
    }

    static void Main(string[] args)
    {
        foreach (bool full in new[] { false, true })
            foreach (bool active in new[] { false, true })
                Draw(args[0], full, active);
    }
}
