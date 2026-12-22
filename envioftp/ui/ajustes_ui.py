"""Formularios de conexión, correo, transferencias e intermediario."""

import queue
import threading
import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

from envioftp.constantes import PUERTO_FTP
from envioftp.ftp.cliente_ftp import cerrar, conectar, listar_dir
from envioftp.configuracion import validar_conexion, validar_relevo, validar_smtp, validar_transferencias
from envioftp.servicios.notificaciones import enviar_correo


def _campos(panel, datos, definiciones):
    """Crea los controles a partir de sus etiquetas, valores y opciones."""
    variables = {}
    panel.columnconfigure(1, weight=1)
    for fila, (campo, etiqueta, opciones) in enumerate(definiciones):
        ttk.Label(panel, text=etiqueta).grid(row=fila, column=0, sticky="w", padx=(0, 10), pady=4)
        valor = datos.get(campo, "")
        if isinstance(valor, bool):
            var = tk.BooleanVar(panel, value=valor)
            control = ttk.Checkbutton(panel, variable=var)
        else:
            var = tk.StringVar(panel, value=valor)
            if opciones:
                control = ttk.Combobox(panel, textvariable=var, values=opciones, state="readonly")
            else:
                control = ttk.Entry(panel, textvariable=var, show="*" if campo == "password" else "")
        control.grid(row=fila, column=1, sticky="ew", pady=4)
        variables[campo] = var
    return variables


def _valores(variables):
    return {
        nombre: var.get() if nombre == "password" or isinstance(var, tk.BooleanVar) else var.get().strip()
        for nombre, var in variables.items()
    }


INTERVALO_PRUEBA_MS = 100


def _probar(ventana, boton, estado, funcion):
    # La prueba de red se ejecuta en otro hilo. Tkinter consulta el resultado por su cola.
    resultado = queue.Queue()
    reloj = ventana
    while reloj.master is not None:
        reloj = reloj.master
    boton.state(["disabled"])
    estado.set("Probando…")

    def trabajo():
        try:
            resultado.put(funcion())
        except Exception as error:
            resultado.put(f"Error: {error}")

    def comprobar():
        if not ventana.winfo_exists():
            return
        try:
            mensaje = resultado.get_nowait()
        except queue.Empty:
            reloj.after(INTERVALO_PRUEBA_MS, comprobar)
        else:
            boton.state(["!disabled"])
            estado.set(mensaje)

    threading.Thread(target=trabajo, daemon=True).start()
    reloj.after(INTERVALO_PRUEBA_MS, comprobar)


class EditorConexion(tk.Toplevel):
    """Edita los datos de un perfil y permite probar su conexión FTP."""

    def __init__(self, parent, datos, nombres_ocupados):
        super().__init__(parent)
        self.title("Editar conexión" if datos else "Nueva conexión")
        self.transient(parent)
        self.minsize(460, 320)
        self.resultado = None
        self.nombres_ocupados = nombres_ocupados
        self.datos = {"port": PUERTO_FTP, "ruta": "/", "tls": False, **datos}
        panel = ttk.Frame(self, padding=12)
        panel.pack(fill="both", expand=True)
        self.vars = _campos(panel, self.datos, (
            ("nombre", "Nombre", None), ("host", "Dirección IP o nombre del servidor", None),
            ("port", "Puerto", None),
            ("user", "Usuario", None), ("password", "Contraseña", None),
            ("ruta", "Carpeta inicial", None), ("tls", "Usar FTPS explícito", None),
        ))
        acciones = ttk.Frame(panel)
        acciones.grid(row=7, columnspan=2, sticky="ew", pady=(8, 0))
        self.probar_boton = ttk.Button(acciones, text="Probar conexión", command=self.probar)
        self.probar_boton.pack(side="left")
        ttk.Button(acciones, text="Aceptar", command=self.aceptar).pack(side="right")
        ttk.Button(acciones, text="Cancelar", command=self.destroy).pack(side="right", padx=6)
        self.estado = tk.StringVar(self)
        ttk.Label(panel, textvariable=self.estado, wraplength=420).grid(
            row=8, columnspan=2, sticky="w", pady=8,
        )
        self.grab_set()

    def recoger(self):
        try:
            datos = validar_conexion({**self.datos, **_valores(self.vars)})
            if datos["nombre"].casefold() in self.nombres_ocupados:
                raise ValueError("Ya existe una conexión con ese nombre.")
            return datos
        except ValueError as error:
            self.estado.set(str(error))
            return None

    def aceptar(self):
        datos = self.recoger()
        if datos is not None:
            self.resultado = datos
            self.destroy()

    def probar(self):
        datos = self.recoger()
        if datos is None:
            return

        def conectar_y_listar():
            ftp = conectar(datos, timeout=15)
            try:
                carpetas, archivos = listar_dir(ftp)
                return f"Conectado a {ftp.pwd()}. {len(carpetas)} carpetas y {len(archivos)} archivos."
            finally:
                cerrar(ftp)

        _probar(self, self.probar_boton, self.estado, conectar_y_listar)


class Ajustes(tk.Toplevel):
    """Mantiene una copia editable hasta que el usuario guarda los cambios."""

    def __init__(self, parent, datos, almacen):
        super().__init__(parent)
        self.title("Ajustes de Envío FTP")
        self.transient(parent)
        self.minsize(540, 430)
        self.datos = deepcopy(datos)
        self.almacen = almacen
        self.resultado = None
        pestanas = ttk.Notebook(self)
        pestanas.pack(fill="both", expand=True, padx=10, pady=10)
        conexiones = ttk.Frame(pestanas, padding=12)
        correo = ttk.Frame(pestanas, padding=12)
        envios = ttk.Frame(pestanas, padding=12)
        relevo = ttk.Frame(pestanas, padding=12)
        archivo = ttk.Frame(pestanas, padding=12)
        pestanas.add(conexiones, text="Conexiones")
        pestanas.add(correo, text="Correo")
        pestanas.add(envios, text="Transferencias")
        pestanas.add(relevo, text="Intermediario")
        pestanas.add(archivo, text="Importar y exportar")
        self._relevo(relevo)
        self._conexiones(conexiones)
        self._correo(correo)
        self.envios_vars = _campos(envios, self.datos, (
            ("extension", "Extensión que se añadirá", None),
            ("reintentos", "Intentos por archivo", None),
        ))
        self._archivo(archivo)
        acciones = ttk.Frame(self, padding=(10, 0, 10, 10))
        acciones.pack(fill="x")
        ttk.Button(acciones, text="Guardar ajustes", command=self.guardar).pack(side="right")
        ttk.Button(acciones, text="Cancelar", command=self.destroy).pack(side="right", padx=6)
        self.grab_set()

    def _conexiones(self, panel):
        self.lista = ttk.Treeview(panel, columns=("nombre", "host"), show="headings", selectmode="browse")
        self.lista.heading("nombre", text="Nombre")
        self.lista.heading("host", text="Servidor")
        self.lista.column("nombre", width=170)
        self.lista.column("host", width=245)
        self.lista.pack(fill="both", expand=True)
        self.lista.bind("<Double-1>", lambda evento: self.editar(self.lista.identify_row(evento.y)))
        acciones = ttk.Frame(panel)
        acciones.pack(fill="x", pady=(8, 0))
        ttk.Button(acciones, text="Añadir", command=lambda: self.editar(None)).pack(side="left")
        ttk.Button(acciones, text="Editar", command=lambda: self.editar(self.seleccion())).pack(side="left", padx=6)
        ttk.Button(acciones, text="Eliminar", command=self.eliminar).pack(side="left")
        self.refrescar()

    def seleccion(self):
        return next(iter(self.lista.selection()), "")

    def refrescar(self, seleccionado=None):
        self.lista.delete(*self.lista.get_children())
        for clave, perfil in self.datos["conexiones"].items():
            self.lista.insert("", "end", iid=clave, values=(perfil["nombre"], perfil["host"]))
        if seleccionado:
            self.lista.selection_set(seleccionado)
        # Conserva el perfil de la cola por su ID aunque cambie su nombre visible.
        seleccionado = self.relevo_ids.get(self.relevo_nombre.get())
        perfiles = self.datos["conexiones"]
        self.relevo_ids = {perfil["nombre"]: clave for clave, perfil in perfiles.items()}
        self.relevo_selector.configure(values=tuple(self.relevo_ids))
        self.relevo_nombre.set(perfiles.get(seleccionado, {}).get("nombre", ""))

    def editar(self, clave):
        if clave == "":
            return
        perfiles = self.datos["conexiones"]
        nombres = {perfil["nombre"].casefold() for otro, perfil in perfiles.items() if otro != clave}
        editor = EditorConexion(self, perfiles.get(clave, {}), nombres)
        self.wait_window(editor)
        self.grab_set()
        if editor.resultado is not None:
            clave = clave or uuid4().hex
            perfiles[clave] = editor.resultado
            self.refrescar(clave)

    def eliminar(self):
        clave = self.seleccion()
        if not clave:
            return
        perfil = self.datos["conexiones"][clave]
        if messagebox.askyesno("Eliminar conexión", f"¿Eliminar «{perfil['nombre']}»?", parent=self):
            del self.datos["conexiones"][clave]
            self.refrescar()

    def _correo(self, panel):
        smtp = self.datos["smtp"]
        self.smtp_vars = _campos(panel, {**smtp, "to": ", ".join(smtp.get("to", []))}, (
            ("activo", "Avisar al terminar cada lote", None), ("host", "Servidor SMTP", None),
            ("port", "Puerto", None), ("modo", "Seguridad", ("starttls", "ssl")),
            ("user", "Usuario", None), ("password", "Contraseña", None),
            ("from", "Remitente", None), ("to", "Destinatarios (separados por comas)", None),
        ))
        self.smtp_boton = ttk.Button(panel, text="Enviar correo de prueba", command=self.probar_correo)
        self.smtp_boton.grid(row=8, columnspan=2, sticky="w", pady=(8, 0))
        self.smtp_estado = tk.StringVar(self)
        ttk.Label(panel, textvariable=self.smtp_estado, wraplength=460).grid(
            row=9, columnspan=2, sticky="w", pady=6,
        )

    def recoger_correo(self, prueba=False):
        datos = {**self.datos["smtp"], **_valores(self.smtp_vars)}
        datos["to"] = [correo.strip() for correo in datos["to"].split(",") if correo.strip()]
        if prueba:
            # El botón de prueba valida el SMTP aunque el aviso automático esté desactivado.
            datos["activo"] = True
        return validar_smtp(datos)

    def _relevo(self, panel):
        relevo = self.datos["relevo"]
        self.relevo_vars = _campos(panel, relevo, (
            ("activo", "Enviar a través del intermediario", None),
            ("destino", "Nombre del perfil de destino", None),
            ("ruta", "Subcarpeta relativa (opcional)", None),
            ("espera", "Espera máxima por archivo (minutos)", None),
        ))
        self.relevo_ids = {perfil["nombre"]: clave for clave, perfil in self.datos["conexiones"].items()}
        perfil = self.datos["conexiones"].get(relevo["perfil"], {})
        self.relevo_nombre = tk.StringVar(panel, value=perfil.get("nombre", ""))
        ttk.Label(panel, text="Perfil FTP de la cola").grid(row=4, column=0, sticky="w", padx=(0, 10), pady=4)
        self.relevo_selector = ttk.Combobox(panel, textvariable=self.relevo_nombre, state="readonly")
        self.relevo_selector.grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Label(
            panel, text="El intermediario debe tener en marcha el proceso de entrega y un perfil con ese nombre.",
            wraplength=480,
        ).grid(row=5, columnspan=2, sticky="w", pady=8)

    def recoger_relevo(self):
        datos = _valores(self.relevo_vars)
        datos["perfil"] = self.relevo_ids.get(self.relevo_nombre.get(), "")
        return validar_relevo(datos, self.datos["conexiones"])

    def _archivo(self, panel):
        self.estado_archivo = tk.StringVar(panel)
        ttk.Button(panel, text="Exportar configuración…", command=self.exportar).pack(anchor="w")
        ttk.Button(panel, text="Importar configuración…", command=self.importar).pack(anchor="w", pady=(12, 0))
        ttk.Label(panel, text="Pulsa Guardar ajustes para aplicar los datos importados.").pack(
            anchor="w", pady=(6, 0),
        )
        ttk.Label(panel, textvariable=self.estado_archivo, wraplength=480).pack(anchor="w", pady=12)

    def exportar(self):
        try:
            datos = self._recoger()
            ruta = filedialog.asksaveasfilename(
                title="Exportar configuración", parent=self, initialfile="envioftp-config.json",
                defaultextension=".json", filetypes=(("Configuración JSON", "*.json"),),
            )
            if ruta:
                self.almacen.exportar(Path(ruta), datos)
                self.estado_archivo.set(f"Configuración exportada a {ruta}")
        except (OSError, ValueError) as error:
            messagebox.showerror("No se pudo exportar la configuración", str(error), parent=self)

    def importar(self):
        ruta = filedialog.askopenfilename(
            title="Importar configuración", parent=self, filetypes=(("Configuración JSON", "*.json"),),
        )
        if not ruta:
            return
        actuales = {**self.datos, "smtp": {**self.datos["smtp"], **_valores(self.smtp_vars)}}
        try:
            datos = self.almacen.importar(Path(ruta), actuales)
        except (OSError, ValueError) as error:
            messagebox.showerror("No se pudo importar la configuración", str(error), parent=self)
            return

        self.datos = datos
        correo = datos["smtp"]
        for variables, valores in (
            (self.smtp_vars, {**correo, "to": ", ".join(correo["to"])}),
            (self.envios_vars, datos),
            (self.relevo_vars, datos["relevo"]),
        ):
            for campo, variable in variables.items():
                variable.set(valores.get(campo, ""))
        perfil = datos["conexiones"].get(datos["relevo"]["perfil"], {})
        self.relevo_ids = {perfil["nombre"]: clave for clave, perfil in datos["conexiones"].items()}
        self.relevo_nombre.set(perfil.get("nombre", ""))
        self.refrescar()
        self.smtp_estado.set("")
        self.estado_archivo.set(f"Configuración cargada desde {ruta}. Revisa los datos y pulsa Guardar ajustes.")

    def probar_correo(self):
        try:
            datos = self.recoger_correo(prueba=True)
        except ValueError as error:
            self.smtp_estado.set(str(error))
            return

        def enviar_prueba():
            enviar_correo(datos, "[Envío FTP] Correo de prueba", "Prueba de notificaciones de Envío FTP.", timeout=20)
            return "El servidor SMTP ha aceptado el correo de prueba."

        _probar(self, self.smtp_boton, self.smtp_estado, enviar_prueba)

    def _recoger(self):
        transferencias = validar_transferencias(_valores(self.envios_vars))
        return {**self.datos, **transferencias, "smtp": self.recoger_correo(), "relevo": self.recoger_relevo()}

    def guardar(self):
        try:
            datos = self._recoger()
            self.almacen.guardar(datos)
        except Exception as error:
            messagebox.showerror("No se pudieron guardar los ajustes", str(error), parent=self)
            return
        self.resultado = datos
        self.destroy()
