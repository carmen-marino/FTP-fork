"""Revisión de los archivos pendientes de envío."""

import tkinter as tk
from tkinter import ttk

from envioftp.servicios.cola import Cola
from envioftp.formatos import fmt_size


class ColaEnvios(tk.Toplevel):
    def __init__(self, parent, archivos: Cola, destino):
        super().__init__(parent)
        self.title("Cola de envíos")
        self.transient(parent)
        self.minsize(630, 300)
        self.archivos = archivos
        self.destino = destino
        self.enviar = False

        panel = ttk.Frame(self, padding=12)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=destino or "Abre una carpeta en Destino para enviar la cola.").pack(anchor="w")
        lista = ttk.Frame(panel)
        lista.pack(fill="both", expand=True, pady=8)
        self.tabla = ttk.Treeview(lista, columns=("perfil", "ruta", "archivo", "tam"), show="headings")
        for clave, etiqueta, ancho in (
            ("perfil", "Origen", 130), ("ruta", "Carpeta", 160), ("archivo", "Archivo", 225), ("tam", "Tamaño", 75),
        ):
            self.tabla.heading(clave, text=etiqueta)
            self.tabla.column(clave, width=ancho, stretch=clave != "tam")
        barra = ttk.Scrollbar(lista, orient="vertical", command=self.tabla.yview)
        self.tabla.configure(yscrollcommand=barra.set)
        self.tabla.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        self.tabla.bind("<<TreeviewSelect>>", lambda _: self._actualizar_botones())

        acciones = ttk.Frame(panel)
        acciones.pack(fill="x")
        self.quitar = ttk.Button(acciones, text="Quitar seleccionados", command=self._quitar)
        self.quitar.pack(side="left")
        self.boton_enviar = ttk.Button(acciones, text="Enviar cola…", command=self._enviar)
        self.boton_enviar.pack(side="right")
        ttk.Button(acciones, text="Cerrar", command=self.destroy).pack(side="right", padx=6)
        self._llenar()
        self.grab_set()

    def _llenar(self):
        self.tabla.delete(*self.tabla.get_children())
        self.claves = {}
        for indice, archivo in enumerate(self.archivos):
            iid = str(indice)
            self.claves[iid] = archivo.clave
            self.tabla.insert(
                "", "end", iid=iid,
                values=(archivo.origen["nombre"], archivo.ruta, archivo.nombre, fmt_size(archivo.tam)),
            )
        self._actualizar_botones()

    def _actualizar_botones(self):
        self.quitar.configure(state="normal" if self.tabla.selection() else "disabled")
        self.boton_enviar.configure(state="normal" if self.destino and self.archivos else "disabled")

    def _quitar(self):
        for iid in self.tabla.selection():
            self.archivos.quitar(self.claves[iid])
        self._llenar()

    def _enviar(self):
        self.enviar = True
        self.destroy()
