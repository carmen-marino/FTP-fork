"""Ventana principal, navegación de los paneles y manejo de eventos de Tkinter."""

import posixpath
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

from envioftp.constantes import EXTENSION_PREDETERMINADA
from envioftp.ui.ajustes_ui import Ajustes
from envioftp.ftp.archivos_ftp import Entrada, abrir_directorio, gestionar
from envioftp.ftp.cliente_ftp import padre
from envioftp.servicios.cola import Cola
from envioftp.ui.cola_ui import ColaEnvios
from envioftp.configuracion import LADOS, LOG_PATH, guardar_rutas, leer_rutas
from envioftp.eventos import (
    DirectorioCargado, ErrorDirectorio, EstadoArchivo, Evento, GestionTerminada, LoteTerminado, Registro,
)
from envioftp.formatos import fmt_dur, fmt_size
from envioftp.modelos import ArchivoEnvio
from envioftp.servicios.transferencias import Transferencia


REFRESCO_MS = 300


class App(tk.Tk):
    """Coordina acciones del usuario y muestra resultados de los hilos de trabajo."""

    def __init__(self, cfg, almacen):
        super().__init__()
        self.cfg = cfg
        self.almacen = almacen
        self.title("Envío FTP")
        self.geometry("1150x760")
        self.minsize(900, 600)

        self.cancel = threading.Event()
        self.trabajando = False
        self.gestionando = False
        self.cerrar_al_terminar = False
        self.consultas = {}  # Identificador de la consulta vigente por panel.
        # Los hilos de FTP y transferencia dejan sus mensajes en esta cola.
        self.uiq: queue.Queue[Evento] = queue.Queue()
        self.sizes = {}
        self.cola_envios = Cola()
        self.enviando_cola = False
        self.transferencia = None
        self.total = 0
        self.last_t = time.monotonic()
        self.last_done = 0
        self.vel = 0.0
        self.rutas_guardadas = leer_rutas()
        self.ruta = dict.fromkeys(LADOS, "/")
        self.cargado = dict.fromkeys(LADOS, False)

        self.trees, self.vars = {}, {}
        self.nav_controles, self.selectores, self.botones_gestion = {}, {}, {}
        self.inicio_arrastre = None
        self.archivos_arrastrados = ()
        self.fila_destino = ""
        self._construir()
        self.protocol("WM_DELETE_WINDOW", self.al_cerrar)
        self.after(REFRESCO_MS, self.tick)

        self._cargar_perfiles()
        if not self.cfg["conexiones"]:
            self.bind("<Map>", self._abrir_ajustes_al_mostrar)

    def _abrir_ajustes_al_mostrar(self, evento):
        if evento.widget is self:
            self.unbind("<Map>")
            self.after_idle(self.abrir_ajustes)

    def _perfil(self, lado):
        return self.cfg["conexiones"].get(self.cfg["seleccion"].get(lado))

    def _en_relevo(self):
        return self.cfg.get("relevo", {}).get("activo", False)

    def _cargar_perfiles(self, anteriores=None):
        """Actualiza los selectores y abre las carpetas de los perfiles que cambiaron."""
        perfiles = self.cfg["conexiones"]
        self.ids = list(perfiles)
        nombres = [f"{perfil['nombre']} ({perfil['host']}:{perfil['port']})" for perfil in perfiles.values()]
        for lado in LADOS:
            selector = self.selectores[lado]
            if lado == "destino" and self._en_relevo():
                self.consultas.pop(lado, None)
                # En modo intermediario el panel muestra la ruta de entrega configurada.
                relevo = self.cfg["relevo"]
                selector.configure(values=())
                selector.set(f"{relevo['destino']} (vía intermediario)")
                arbol = self.trees[lado]
                arbol.delete(*arbol.get_children())
                self.ruta[lado] = relevo["ruta"] or "."
                self.vars[lado].set(self.ruta[lado])
                self.cargado[lado] = relevo["perfil"] in perfiles
                continue
            selector.configure(values=nombres)
            clave = self.cfg["seleccion"].get(lado)
            if clave not in perfiles:
                indice = min(LADOS.index(lado), len(self.ids) - 1)
                clave = self.ids[indice] if self.ids else None
                self.cfg["seleccion"][lado] = clave
            if clave:
                selector.current(self.ids.index(clave))
            else:
                selector.set("")
            if anteriores is None or anteriores[lado] != (clave, self._perfil(lado)):
                if anteriores and anteriores[lado][0] == clave:
                    anterior = anteriores[lado][1] or {}
                    actual = self._perfil(lado) or {}
                    if any(anterior.get(campo) != actual.get(campo) for campo in ("host", "port", "user", "ruta", "tls")):
                        self.rutas_guardadas.get(lado, {}).pop(clave, None)
                self._abrir_perfil(lado)
        self._refrescar_botones()

    def _abrir_perfil(self, lado):
        perfil = self._perfil(lado)
        self.consultas.pop(lado, None)
        self.cargado[lado] = False
        tree = self.trees[lado]
        tree.delete(*tree.get_children())
        inicial = (perfil or {}).get("ruta") or "/"
        # Prueba la última carpeta visitada y conserva la inicial como alternativa.
        clave = self.cfg["seleccion"].get(lado)
        self.ruta[lado] = self.rutas_guardadas.get(lado, {}).get(clave) or inicial
        self.vars[lado].set(self.ruta[lado])
        if perfil:
            self.navegar(lado, self.ruta[lado], alt=inicial)

    def seleccionar_perfil(self, lado):
        indice = self.selectores[lado].current()
        if indice < 0:
            return
        clave = self.ids[indice]
        anterior = self.cfg["seleccion"].get(lado)
        if clave == anterior:
            return
        self.cfg["seleccion"][lado] = clave
        try:
            self.almacen.guardar(self.cfg)
        except Exception as error:
            self.cfg["seleccion"][lado] = anterior
            self.selectores[lado].current(self.ids.index(anterior))
            messagebox.showerror("No se pudo guardar la selección", str(error), parent=self)
            return
        self._abrir_perfil(lado)

    def abrir_ajustes(self):
        if not self._libre():
            return
        anteriores = {lado: (self.cfg["seleccion"].get(lado), self._perfil(lado)) for lado in LADOS}
        relevo_anterior = self._en_relevo()
        ventana = Ajustes(self, self.cfg, self.almacen)
        self.wait_window(ventana)
        if ventana.resultado is not None:
            self.cfg = ventana.resultado
            if relevo_anterior and not self._en_relevo():
                anteriores["destino"] = (None, None)
            self._cargar_perfiles(anteriores)

    # ---- interfaz
    def _panel(self, parent, lado, titulo):
        f = ttk.LabelFrame(parent, text=titulo, padding=6)
        selector = ttk.Combobox(f, state="readonly")
        selector.pack(fill="x", pady=(0, 6))
        selector.bind("<<ComboboxSelected>>", lambda e: self.seleccionar_perfil(lado))
        self.selectores[lado] = selector
        barra = ttk.Frame(f)
        barra.pack(fill="x")
        b_up = ttk.Button(barra, text="↑", width=3, command=lambda: self.subir(lado))
        b_up.pack(side="left")
        var = tk.StringVar(value=self.ruta[lado])
        ent = ttk.Entry(barra, textvariable=var)
        ent.pack(side="left", fill="x", expand=True, padx=4)
        ent.bind("<Return>", lambda e: self.navegar(lado, var.get()))
        b_rf = ttk.Button(barra, text="⟳", width=3, command=lambda: self.navegar(lado, self.ruta[lado]))
        b_rf.pack(side="left")
        self.nav_controles[lado] = (b_up, ent, b_rf)
        self.vars[lado] = var

        cuerpo = ttk.Frame(f)
        cuerpo.pack(fill="both", expand=True, pady=(6, 0))
        tree = ttk.Treeview(cuerpo, columns=("nombre", "tam", "estado"), show="headings",
                            selectmode="extended")
        tree.heading("nombre", text="Nombre")
        tree.heading("tam", text="Tamaño")
        tree.heading("estado", text="Estado")
        tree.column("nombre", width=330)
        tree.column("tam", width=90, anchor="e")
        if lado == "origen":
            tree.column("estado", width=110)
            tree.bind("<ButtonPress-1>", self._preparar_arrastre)
            tree.bind("<B1-Motion>", self._mover_arrastre)
            tree.bind("<ButtonRelease-1>", self._soltar_arrastre)
            tree.bind("<Escape>", self._limpiar_arrastre)
        else:
            tree.configure(displaycolumns=("nombre", "tam"))
            tree.tag_configure("gris", foreground="#808080")
            tree.tag_configure("soltar", background="#cce4fa")
        sb = ttk.Scrollbar(cuerpo, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda e: self.doble_click(lado, e))
        tree.bind("<<TreeviewSelect>>", lambda e: self._refrescar_gestion(lado))
        self.trees[lado] = tree
        controles = ttk.Frame(f)
        controles.pack(fill="x", pady=(6, 0))
        crear = ttk.Button(controles, text="Nueva carpeta…", command=lambda: self.nueva_carpeta(lado))
        renombrar = ttk.Button(controles, text="Renombrar carpeta…", command=lambda: self.renombrar_carpeta(lado))
        eliminar = ttk.Button(controles, text="Eliminar…", command=lambda: self.eliminar_seleccion(lado))
        crear.pack(side="left")
        renombrar.pack(side="left", padx=6)
        eliminar.pack(side="right")
        self.botones_gestion[lado] = (crear, renombrar, eliminar)
        return f

    def _construir(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.btn_ajustes = ttk.Button(top, text="Ajustes…", command=self.abrir_ajustes)
        self.btn_ajustes.pack(side="left", padx=(0, 6))
        self.btn_todo = ttk.Button(top, text="Seleccionar todos los archivos", command=self.sel_todo)
        self.btn_todo.pack(side="left")
        self.btn_actualizar = ttk.Button(top, text="Actualizar vista", command=self.actualizar_vista)
        self.btn_actualizar.pack(side="left", padx=6)
        self.btn_encolar = ttk.Button(top, text="Añadir a la cola", command=self.encolar_seleccion)
        self.btn_encolar.pack(side="left")
        self.btn_cola = ttk.Button(top, text="Cola (0)…", command=self.abrir_cola)
        self.btn_cola.pack(side="left", padx=6)
        self.btn_cancel = ttk.Button(top, text="■ Cancelar", command=self.cancelar, state="disabled")
        self.btn_cancel.pack(side="right")
        self.btn_enviar = ttk.Button(top, text="▶ Enviar seleccionados", command=self.enviar_click)
        self.btn_enviar.pack(side="right", padx=6)

        paneles = ttk.PanedWindow(self, orient="horizontal")
        paneles.pack(fill="both", expand=True, padx=8)
        paneles.add(self._panel(paneles, "origen", "Origen"), weight=1)
        paneles.add(self._panel(paneles, "destino", "Destino"), weight=1)

        pf = ttk.Frame(self, padding=(8, 8, 8, 0))
        pf.pack(fill="x")
        self.lbl_file = ttk.Label(pf, text="Archivo: —")
        self.lbl_file.pack(anchor="w")
        self.pb_file = ttk.Progressbar(pf, maximum=100)
        self.pb_file.pack(fill="x", pady=(0, 6))
        self.lbl_total = ttk.Label(pf, text="Total: —")
        self.lbl_total.pack(anchor="w")
        self.pb_total = ttk.Progressbar(pf, maximum=100)
        self.pb_total.pack(fill="x", pady=(0, 6))

        lf = ttk.Frame(self, padding=8)
        lf.pack(fill="x")
        self.txt = tk.Text(lf, height=8, state="disabled", wrap="word")
        self.txt.pack(fill="both", expand=True)

    def log(self, texto):
        linea = f"[{datetime.now():%H:%M:%S}] {texto}"
        self.uiq.put(Registro(linea))
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {linea}\n")
        except (OSError, UnicodeError) as error:
            self.uiq.put(Registro(f"No se pudo escribir el registro: {error}"))

    def _log_ui(self, linea):
        self.txt.configure(state="normal")
        self.txt.insert("end", linea + "\n")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _libre(self):
        return not self.trabajando and not self.gestionando

    def _panel_disponible(self, lado):
        return self._libre() and lado not in self.consultas and self.cargado[lado]

    def _puede_navegar(self, lado):
        return self._libre() and lado not in self.consultas and self._perfil_navegable(lado) is not None

    def _puede_gestionar(self, lado):
        return self._panel_disponible(lado) and self._perfil_navegable(lado) is not None

    def _refrescar_botones(self):
        libre = self._libre()
        for lado in LADOS:
            remoto = lado == "destino" and self._en_relevo()
            self.selectores[lado].configure(state="readonly" if libre and self.ids and not remoto else "disabled")
            estado = "normal" if self._puede_navegar(lado) else "disabled"
            for control in self.nav_controles[lado]:
                control.configure(state=estado)
            self._refrescar_gestion(lado)
        self.btn_ajustes.configure(state="normal" if libre else "disabled")
        origen = "normal" if self._panel_disponible("origen") else "disabled"
        self.btn_todo.configure(state=origen)
        self.btn_encolar.configure(state=origen)
        actualizar = any(self._puede_navegar(lado) for lado in LADOS)
        self.btn_actualizar.configure(state="normal" if actualizar else "disabled")
        self.btn_cola.configure(
            text=f"Cola ({len(self.cola_envios)})…", state="normal" if libre and self.cola_envios else "disabled",
        )
        self.btn_enviar.configure(state="normal" if self._puede_enviar() else "disabled")
        self.btn_cancel.configure(state="normal" if self.trabajando else "disabled")

    def _refrescar_gestion(self, lado):
        crear, renombrar, eliminar = self.botones_gestion[lado]
        disponible = self._puede_gestionar(lado)
        filas = self.trees[lado].selection() if disponible else ()
        crear.state(["!disabled"] if disponible else ["disabled"])
        renombrable = len(filas) == 1 and filas[0].startswith("d:")
        renombrar.state(["!disabled"] if renombrable else ["disabled"])
        eliminable = filas and all(fila.startswith(("f:", "d:")) for fila in filas)
        eliminar.state(["!disabled"] if eliminable else ["disabled"])

    def _pedir_nombre_carpeta(self, lado, titulo, nombre=""):
        perfil = self._perfil(lado)
        valor = simpledialog.askstring(
            titulo, f"{perfil['nombre']} ({perfil['host']})\nCarpeta: {self.ruta[lado]}\n\nNombre:",
            initialvalue=nombre, parent=self,
        )
        if valor is None:
            return
        valor = valor.strip()
        if valor in ("", ".", "..") or any(c in "/\\" or ord(c) < 32 for c in valor):
            messagebox.showwarning(titulo, "Escribe un nombre de carpeta válido.", parent=self)
            return
        return valor

    def nueva_carpeta(self, lado):
        if self._puede_gestionar(lado):
            nombre = self._pedir_nombre_carpeta(lado, "Nueva carpeta")
            if nombre is not None:
                self._iniciar_gestion(lado, "crear", nombre=nombre)

    def renombrar_carpeta(self, lado):
        filas = self.trees[lado].selection()
        if not self._puede_gestionar(lado) or len(filas) != 1 or not filas[0].startswith("d:"):
            return
        anterior = filas[0][2:]
        nombre = self._pedir_nombre_carpeta(lado, "Renombrar carpeta", anterior)
        if nombre is not None and nombre != anterior:
            self._iniciar_gestion(lado, "renombrar", filas, nombre)

    def eliminar_seleccion(self, lado):
        filas = self.trees[lado].selection()
        if not self._puede_gestionar(lado) or not filas or any(not f.startswith(("f:", "d:")) for f in filas):
            return
        perfil = self._perfil(lado)
        nombres = "\n".join(f"• {fila[2:]}" for fila in filas[:10])
        if len(filas) > 10:
            nombres += f"\n… y {len(filas) - 10} más."
        info_carpetas = "\n\nSe pueden eliminar carpetas vacías." if any(f.startswith("d:") for f in filas) else ""
        panel = lado.capitalize()
        if not messagebox.askyesno(
            f"Eliminar en {panel}",
            f"¿Eliminar permanentemente la selección en {perfil['nombre']} ({perfil['host']})?\n\n"
            f"Carpeta: {self.ruta[lado]}\n\n{nombres}{info_carpetas}",
            default="no", parent=self,
        ):
            return
        self._iniciar_gestion(lado, "eliminar", filas)

    def _iniciar_gestion(self, lado, accion, filas=(), nombre=None):
        self.gestionando = True
        self._refrescar_botones()
        args = (lado, self._perfil(lado), self.ruta[lado], accion, filas, nombre)
        threading.Thread(target=self._gestion_worker, args=args, daemon=True).start()

    def _gestion_worker(self, lado, perfil, ruta, accion, filas, nombre):
        """Abre la carpeta remota y envía a la interfaz el resultado de la operación."""
        try:
            entradas = [Entrada(fila[2:], fila.startswith("d:")) for fila in filas]
            abrir, errores = gestionar(
                perfil, ruta, accion, entradas, nombre, lambda texto: self.log(f"{lado.capitalize()}: {texto}"),
            )
        except Exception as error:
            # El hilo debe liberar la interfaz incluso si falla el servicio.
            abrir, errores = ruta, [f"{type(error).__name__}: {error}"]
        self.uiq.put(GestionTerminada(lado, ruta, abrir, errores))

    # ---- navegación
    def _perfil_navegable(self, lado):
        if lado == "destino" and self._en_relevo():
            return None
        return self._perfil(lado)

    def actualizar_vista(self):
        for lado in LADOS:
            if self._puede_navegar(lado):
                self.navegar(lado, self.ruta[lado])

    def navegar(self, lado, ruta, alt=None):
        if not self._puede_navegar(lado):
            return
        perfil = self._perfil(lado)
        ruta = (ruta or "/").strip() or "/"
        consulta = object()
        self.consultas[lado] = consulta
        self._refrescar_botones()
        threading.Thread(target=self._nav_worker, args=(lado, perfil, ruta, alt, consulta), daemon=True).start()

    def _nav_worker(self, lado, perfil, ruta, alt, consulta):
        """Obtiene el listado en segundo plano y publica la ruta real del servidor."""
        try:
            real, dirs, files = abrir_directorio(perfil, ruta, alt)
            self.uiq.put(DirectorioCargado(lado, consulta, real, dirs, files))
        except Exception as e:
            self.uiq.put(ErrorDirectorio(lado, consulta, ruta, str(e)))

    def subir(self, lado):
        self.navegar(lado, padre(self.ruta[lado]))

    def doble_click(self, lado, ev):
        if not self._puede_navegar(lado):
            return
        iid = self.trees[lado].identify_row(ev.y)
        if iid == "up":
            self.subir(lado)
        elif iid.startswith("d:"):
            self.navegar(lado, posixpath.join(self.ruta[lado], iid[2:]))
        elif lado == "origen":
            self._preparar_arrastre(ev)

    def _llenar(self, lado, ruta, dirs, files):
        tree = self.trees[lado]
        # Al recargar la misma carpeta, recupera la selección que siga disponible.
        seleccion = tree.selection() if ruta == self.ruta[lado] else ()
        tree.delete(*tree.get_children())
        self.ruta[lado] = ruta
        self.cargado[lado] = True
        self.vars[lado].set(ruta)
        if ruta != "/":
            tree.insert("", "end", iid="up", values=("📁  ..  (subir)", "", ""))
        for d in dirs:
            tree.insert("", "end", iid="d:" + d, values=("📁  " + d, "", ""))
        for n, s in files:
            tree.insert("", "end", iid="f:" + n, values=("      " + n, fmt_size(s), ""),
                        tags=("gris",) if lado == "destino" else ())
        if seleccion:
            tree.selection_set([iid for iid in seleccion if tree.exists(iid)])
        if lado == "origen":
            self.sizes = {n: s for n, s in files}
        self._log_ui(f"[{datetime.now():%H:%M:%S}] {lado.capitalize()}: {ruta} "
                     f"({len(dirs)} carpeta(s), {len(files)} archivo(s))")
        clave = self.cfg["seleccion"][lado]
        self.rutas_guardadas.setdefault(lado, {})[clave] = ruta
        try:
            guardar_rutas(self.rutas_guardadas)
        except OSError as error:
            self.log(f"No se pudo guardar la última carpeta: {error}")

    def sel_todo(self):
        t = self.trees["origen"]
        t.selection_set([i for i in t.get_children() if i.startswith("f:")])

    def _puede_enviar(self):
        return all(self._panel_disponible(lado) for lado in LADOS)

    def _preparar_arrastre(self, evento):
        self._limpiar_arrastre()
        if not self._puede_enviar() or evento.widget.identify_region(evento.x, evento.y) != "cell":
            return
        fila = evento.widget.identify_row(evento.y)
        if fila.startswith("f:"):
            seleccion = evento.widget.selection()
            # Tk selecciona solo la fila pulsada antes de que pueda distinguir un clic de un arrastre.
            modificadores = evento.state & 0x0005  # Mayús o Ctrl
            conservar = seleccion if fila in seleccion and not modificadores else ()
            self.inicio_arrastre = (evento.x_root, evento.y_root, fila, conservar)

    def _mover_arrastre(self, evento):
        if self.inicio_arrastre is None:
            return
        if not self._puede_enviar():
            return self._limpiar_arrastre()
        if not self.archivos_arrastrados:
            x, y, fila, seleccion = self.inicio_arrastre
            # Un desplazamiento corto sigue comportándose como un clic.
            if max(abs(evento.x_root - x), abs(evento.y_root - y)) < 6:
                return
            filas = seleccion or evento.widget.selection()
            if fila not in filas:
                return self._limpiar_arrastre()
            self.archivos_arrastrados = tuple(iid for iid in filas if iid.startswith("f:"))
            evento.widget.selection_set(self.archivos_arrastrados)
        ruta, fila = self._destino_arrastre(evento)
        self._marcar_destino(fila)
        evento.widget.configure(cursor="hand2" if ruta is not None else "X_cursor")
        return "break"

    def _destino_arrastre(self, evento):
        """Devuelve la ruta de la subcarpeta señalada o de la carpeta abierta."""
        destino = self.trees["destino"]
        if self.winfo_containing(evento.x_root, evento.y_root) is not destino:
            return None, ""
        x = evento.x_root - destino.winfo_rootx()
        y = evento.y_root - destino.winfo_rooty()
        fila = destino.identify_row(y)
        if fila == "up" or destino.identify_region(x, y) in ("heading", "separator"):
            return None, ""
        ruta = self.ruta["destino"]
        if fila.startswith("d:"):
            return posixpath.join(ruta, fila[2:]), fila
        return ruta, ""

    def _marcar_destino(self, fila):
        if fila == self.fila_destino:
            return
        destino = self.trees["destino"]
        if self.fila_destino and destino.exists(self.fila_destino):
            tags = destino.item(self.fila_destino, "tags")
            destino.item(self.fila_destino, tags=tuple(tag for tag in tags if tag != "soltar"))
        if fila:
            destino.item(fila, tags=(*destino.item(fila, "tags"), "soltar"))
        self.fila_destino = fila

    def _limpiar_arrastre(self, evento=None):
        activo = self.inicio_arrastre is not None
        if self.archivos_arrastrados:
            self.trees["origen"].configure(cursor="")
            self._marcar_destino("")
        self.inicio_arrastre = None
        self.archivos_arrastrados = ()
        if evento is not None and activo:
            return "break"

    def _soltar_arrastre(self, evento):
        archivos = self.archivos_arrastrados
        self._limpiar_arrastre()
        if not archivos:
            return
        if self._puede_enviar():
            ruta, _ = self._destino_arrastre(evento)
            if ruta is not None:
                self._enviar(archivos, ruta)
        return "break"

    # ---- bucle de refresco de la interfaz
    def tick(self):
        """Consume los eventos pendientes en el hilo de Tkinter."""
        while True:
            try:
                evento = self.uiq.get_nowait()
            except queue.Empty:
                break
            if self.cerrar_al_terminar and isinstance(evento, (GestionTerminada, LoteTerminado)):
                self.destroy()
                return
            self._procesar_evento(evento)
        if self.trabajando:
            self._actualizar_progreso()
        self.after(REFRESCO_MS, self.tick)

    def _procesar_evento(self, evento: Evento):
        if isinstance(evento, Registro):
            self._log_ui(evento.linea)
        elif isinstance(evento, (DirectorioCargado, ErrorDirectorio)):
            self._terminar_consulta(evento)
        elif isinstance(evento, EstadoArchivo):
            archivo = evento.archivo
            if (archivo.perfil_id, archivo.ruta) == (self.cfg["seleccion"].get("origen"), self.ruta["origen"]):
                arbol = self.trees["origen"]
                fila = "f:" + archivo.nombre
                if arbol.exists(fila):
                    arbol.set(fila, "estado", evento.texto)
        elif isinstance(evento, LoteTerminado):
            self._terminar_lote(evento)
        elif isinstance(evento, GestionTerminada):
            self._terminar_gestion(evento)

    def _terminar_consulta(self, evento: DirectorioCargado | ErrorDirectorio):
        lado = evento.lado
        if self.consultas.get(lado) is not evento.consulta:
            return  # El usuario cambió de perfil mientras esperaba.
        del self.consultas[lado]
        if isinstance(evento, DirectorioCargado):
            self._llenar(lado, evento.ruta, evento.carpetas, evento.archivos)
        else:
            self.vars[lado].set(self.ruta[lado])
            self.log(f"ERROR al abrir '{evento.ruta}' en {lado}: {evento.error}")
        self._refrescar_botones()

    def _terminar_lote(self, evento: LoteTerminado):
        self.trabajando = False
        if self.enviando_cola:
            self.cola_envios.aplicar_resultados(evento.resultados)
            self.enviando_cola = False
        self._refrescar_botones()
        self.pb_file["value"] = 0
        messagebox.showinfo("Envío terminado", evento.resumen)
        self.navegar("destino", self.transferencia.dst_dir)

    def _terminar_gestion(self, evento: GestionTerminada):
        self.gestionando = False
        self._refrescar_botones()
        for error in evento.errores:
            self.log(f"ERROR en {evento.lado}: {error}")
        if evento.errores:
            messagebox.showwarning(f"Gestión de {evento.lado}", "\n".join(evento.errores[:5]), parent=self)
        self.navegar(evento.lado, evento.abrir, alt=evento.ruta)

    def _actualizar_progreso(self):
        p = self.transferencia.progreso
        n_act, n_tot = self.transferencia.idx
        self.pb_file["value"] = 100 * p.enviados / (p.tam or 1)
        total_done = self.transferencia.hecho_previo + p.enviados
        self.pb_total["value"] = 100 * total_done / (self.total or 1)
        ahora = time.monotonic()
        if ahora - self.last_t >= 1:
            self.vel = max(0.0, (total_done - self.last_done) / (ahora - self.last_t))
            self.last_t, self.last_done = ahora, total_done
        eta = (self.total - total_done) / self.vel if self.vel > 0 else 0
        self.lbl_file.configure(text=f"Archivo {n_act}/{n_tot}: {p.nombre}  "
                                     f"({fmt_size(p.enviados)} / {fmt_size(p.tam)})"
                                     + (f" · {self.transferencia.etapa}" if self.transferencia.etapa else ""))
        self.lbl_total.configure(text=f"Total: {fmt_size(total_done)} / {fmt_size(self.total)}   "
                                      f"{fmt_size(self.vel)}/s   "
                                      f"Restante: {fmt_dur(eta) if eta else '—'}")


    # ---- envío
    def enviar_click(self):
        self._enviar(self.trees["origen"].selection(), self.ruta["destino"])

    def _enviar(self, filas, dst_dir):
        if not self._puede_enviar():
            return
        self._enviar_lote(self._archivos_de_origen(filas), dst_dir)

    def _archivos_de_origen(self, filas):
        perfil_id = self.cfg["seleccion"].get("origen")
        origen, ruta = self._perfil("origen"), self.ruta["origen"]
        return [
            ArchivoEnvio(iid[2:], self.sizes[iid[2:]], origen, ruta, perfil_id)
            for iid in filas if iid.startswith("f:") and iid[2:] in self.sizes
        ]

    def encolar_seleccion(self):
        if not self._panel_disponible("origen"):
            return
        archivos = self._archivos_de_origen(self.trees["origen"].selection())
        if not archivos:
            messagebox.showinfo("Cola de envíos", "Selecciona archivos en Origen para añadirlos.", parent=self)
            return
        self.cola_envios.agregar(archivos)
        self._refrescar_botones()

    def abrir_cola(self):
        if not self._libre():
            return
        ruta = self.ruta["destino"]
        destino = self._ruta_de_entrega(ruta) if self._panel_disponible("destino") else ""
        ventana = ColaEnvios(self, self.cola_envios, destino)
        self.wait_window(ventana)
        self._refrescar_botones()
        if ventana.enviar:
            self._enviar_cola(ruta)

    def _enviar_cola(self, ruta):
        if not self._panel_disponible("destino") or not self.cola_envios:
            return
        try:
            items = self.cola_envios.preparar(self.cfg["conexiones"])
        except ValueError as error:
            messagebox.showwarning("Cola de envíos", str(error), parent=self)
            return
        self._enviar_lote(items, ruta, desde_cola=True)

    def _ruta_de_entrega(self, ruta):
        if self._en_relevo():
            return f"{self.cfg['relevo']['destino']}  {ruta} (ruta relativa)"
        destino = self._perfil("destino")
        return f"{destino['nombre']} ({destino['host']})  {ruta}"

    def _enviar_lote(self, items, dst_dir, desde_cola=False):
        if not items:
            messagebox.showinfo("Envío FTP", "Selecciona al menos un archivo en el panel de ORIGEN.\n"
                                             "(Las carpetas no se envían: entra en ellas con doble clic.)")
            return
        total = sum(archivo.tam for archivo in items)
        ext = self.cfg.get("extension", EXTENSION_PREDETERMINADA)
        fuentes = list(dict.fromkeys(f"{a.origen['nombre']} ({a.origen['host']})  {a.ruta}" for a in items))
        desde = "\n".join(fuentes[:5])
        if len(fuentes) > 5:
            desde += f"\n… y {len(fuentes) - 5} más."
        relevo = None
        via = ""
        if self._en_relevo():
            opciones = self.cfg["relevo"]
            cola = self.cfg["conexiones"][opciones["perfil"]]
            relevo = {**opciones, "conexion": cola}
            via = f"VÍA:  {cola['nombre']} ({cola['host']})\n"
        if not messagebox.askyesno(
                "Confirmar envío",
                f"{len(items)} archivo(s), {fmt_size(total)}\n\n"
                f"DESDE:  {desde}\n"
                f"{via}HACIA:  {self._ruta_de_entrega(dst_dir)}\n\n"
                f"Se añadirá la extensión {ext}.\n\n¿Continuar?"):
            return
        self.cancel.clear()
        self.trabajando = True
        self.enviando_cola = desde_cola
        self.total = total
        self.last_t, self.last_done, self.vel = time.monotonic(), 0, 0.0
        self._refrescar_botones()
        cfg = {**self.cfg, "destino": self._perfil("destino"), "relevo": relevo}
        # El hilo trabaja con los perfiles y las rutas que el usuario confirmó.
        self.transferencia = Transferencia(cfg, dst_dir, self.cancel, self.uiq.put, self.log)
        threading.Thread(target=self.transferencia.ejecutar, args=(items,), daemon=True).start()

    def cancelar(self):
        if messagebox.askyesno("Cancelar", "¿Cancelar el envío en curso?\n"
                                           "El archivo parcial quedará como .part en el destino "
                                           "y se reanudará la próxima vez."):
            self.cancel.set()
            self.log("Cancelando…")

    def al_cerrar(self):
        # Las operaciones remotas en curso notifican cuándo se puede cerrar la ventana.
        if self.gestionando:
            self.cerrar_al_terminar = True
            return
        if self.trabajando:
            if self.cerrar_al_terminar:
                return
            if not messagebox.askyesno("Salir", "Hay un envío en curso. ¿Cancelarlo y salir?"):
                return
            self.cerrar_al_terminar = True
            self.cancel.set()
            self.log("Cancelando el envío antes de salir…")
            return
        self.destroy()
