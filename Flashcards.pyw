"""Start Flashcards without the command-line window: double-click this file on Windows.

It runs the same app as main.py. Windows opens .pyw files with pythonw, which
shows no console, so the status lines main.py prints are not shown. If the
app cannot start at all, this file shows why in a message box instead.
"""
import os
import runpy
import sys
import traceback

MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")

try:
    flashcards = runpy.run_path(MAIN, run_name="__main__")
except Exception as error:
    if sys.stderr:
        traceback.print_exc()
    import tkinter
    from tkinter import messagebox
    hint = ("\n\nInstall the missing packages with:\npip install -r requirements.txt"
            if isinstance(error, ImportError) else "")
    root = tkinter.Tk()
    root.withdraw()
    messagebox.showerror("Flashcards", f"Flashcards could not start:\n{type(error).__name__}: {error}{hint}")
    root.destroy()
