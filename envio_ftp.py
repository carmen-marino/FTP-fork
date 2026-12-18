"""Navegador y herramienta de transferencias FTP para Windows."""

import sys
import tkinter as tk
from tkinter import messagebox

from configuracion import Configuracion
from interfaz import App


def main():
    almacen = Configuracion()
    try:
        cfg = almacen.cargar()
    except Exception as error:
        ventana = tk.Tk()
        ventana.withdraw()
        messagebox.showerror("Error de configuración", str(error), parent=ventana)
        ventana.destroy()
        return
    app = App(cfg, almacen)
    app.mainloop()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--procesar-cola"]:
        from relevo_worker import main as procesar_cola

        raise SystemExit(procesar_cola(sys.argv[2:]))
    main()
