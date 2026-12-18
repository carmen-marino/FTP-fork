import posixpath
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

from ajustes_ui import Ajustes
from cliente_ftp import cerrar, conectar, listar_dir, padre
from configuracion import LADOS, LOG_PATH, guardar_rutas, leer_rutas
from transferencias import Transferencia, fmt_dur, fmt_size

class App(tk.Tk):
    def __init__(self, cfg, almacen):
        super().__init__()
        self.cfg = cfg
        self.almacen = almacen
        self.title("Envío FTP")
        self.geometry("1150x760")
        self.minsize(900, 600)

        self.cancel = threading.Event()
        self.trabajando = False
        self.cerrar_al_terminar = False
        self.cargando = 0
        self.uiq = queue.Queue()
        self.sizes = {}
        self.transferencia = None
        self.total = 0
        self.last_t = time.time()
        self.last_done = 0
        self.vel = 0.0
        self.rutas_guardadas = leer_rutas()
        self.ruta = dict.fromkeys(LADOS, "/")
        self.cargado = dict.fromkeys(LADOS, False)

        self.trees, self.vars = {}, {}
        self.nav_controles, self.selectores = {}, {}
        self._construir()
        self.protocol("WM_DELETE_WINDOW", self.al_cerrar)
        self.after(300, self.tick)

        self._cargar_perfiles()
        if not self.cfg["conexiones"]:
            self.bind("<Map>", self._abrir_ajustes_al_mostrar)

    def _abrir_ajustes_al_mostrar(self, evento):
        if evento.widget is self:
            self.unbind("<Map>")
            self.after_idle(self.abrir_ajustes)

    def _perfil(self, lado):
        return self.cfg["conexiones"].get(self.cfg["seleccion"].get(lado))

    def _cargar_perfiles(self, anteriores=None):
        perfiles = self.cfg["conexiones"]
        self.ids = list(perfiles)
        nombres = [f"{perfil['nombre']} ({perfil['host']}:{perfil['port']})" for perfil in perfiles.values()]
        for lado in LADOS:
            selector = self.selectores[lado]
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
        self.cargado[lado] = False
        tree = self.trees[lado]
        tree.delete(*tree.get_children())
        inicial = (perfil or {}).get("ruta") or "/"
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
        if self.trabajando or self.cargando:
            return
        anteriores = {lado: (self.cfg["seleccion"].get(lado), self._perfil(lado)) for lado in LADOS}
        ventana = Ajustes(self, self.cfg, self.almacen)
        self.wait_window(ventana)
        if ventana.resultado is not None:
            self.cfg = ventana.resultado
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
                            selectmode="extended" if lado == "origen" else "browse")
        tree.heading("nombre", text="Nombre")
        tree.heading("tam", text="Tamaño")
        tree.heading("estado", text="Estado")
        tree.column("nombre", width=330)
        tree.column("tam", width=90, anchor="e")
        if lado == "origen":
            tree.column("estado", width=110)
        else:
            tree.configure(displaycolumns=("nombre", "tam"))
            tree.tag_configure("gris", foreground="#808080")
        sb = ttk.Scrollbar(cuerpo, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda e: self.doble_click(lado, e))
        self.trees[lado] = tree
        return f

    def _construir(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.btn_ajustes = ttk.Button(top, text="Ajustes…", command=self.abrir_ajustes)
        self.btn_ajustes.pack(side="left", padx=(0, 6))
        self.btn_todo = ttk.Button(top, text="Seleccionar todos los archivos", command=self.sel_todo)
        self.btn_todo.pack(side="left")
        self.btn_mkd = ttk.Button(top, text="📁+ Nueva carpeta en destino", command=self.nueva_carpeta)
        self.btn_mkd.pack(side="left", padx=6)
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
        self.uiq.put(("log", linea))
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {linea}\n")
        except Exception:
            pass

    def _log_ui(self, linea):
        self.txt.configure(state="normal")
        self.txt.insert("end", linea + "\n")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _refrescar_botones(self):
        libre = not self.trabajando and self.cargando == 0
        for lado in LADOS:
            self.selectores[lado].configure(state="readonly" if libre and self.ids else "disabled")
            for control in self.nav_controles[lado]:
                control.configure(state="normal" if libre and self._perfil(lado) else "disabled")
        self.btn_ajustes.configure(state="normal" if libre else "disabled")
        self.btn_todo.configure(state="normal" if libre and self.cargado["origen"] else "disabled")
        self.btn_mkd.configure(state="normal" if libre and self.cargado["destino"] else "disabled")
        self.btn_enviar.configure(state="normal" if libre and all(self.cargado.values()) else "disabled")
        self.btn_cancel.configure(state="normal" if self.trabajando else "disabled")

    # ---- navegación
    def navegar(self, lado, ruta, mkd=None, alt=None):
        perfil = self._perfil(lado)
        if self.trabajando or perfil is None:
            return
        ruta = (ruta or "/").strip() or "/"
        self.cargando += 1
        self._refrescar_botones()
        threading.Thread(target=self._nav_worker, args=(lado, perfil, ruta, mkd, alt), daemon=True).start()

    def _nav_worker(self, lado, perfil, ruta, mkd, alt):
        ftp = None
        try:
            try:
                ftp = conectar(perfil, ruta)
            except Exception:
                if not alt or alt == ruta:
                    raise
                ftp = conectar(perfil, alt)
            if mkd:
                ftp.mkd(mkd)
                ftp.cwd(mkd)
            real = ftp.pwd()
            dirs, files = listar_dir(ftp)
            self.uiq.put(("dir", lado, real, dirs, files))
        except Exception as e:
            self.log(f"ERROR al abrir '{ruta}' en {lado}: {e}")
            self.uiq.put(("direrror", lado))
        finally:
            cerrar(ftp)

    def subir(self, lado):
        self.navegar(lado, padre(self.ruta[lado]))

    def doble_click(self, lado, ev):
        if self.trabajando or self.cargando:
            return
        iid = self.trees[lado].identify_row(ev.y)
        if iid == "up":
            self.subir(lado)
        elif iid.startswith("d:"):
            self.navegar(lado, posixpath.join(self.ruta[lado], iid[2:]))

    def nueva_carpeta(self):
        nombre = simpledialog.askstring("Nueva carpeta", f"Nombre de la carpeta nueva en:\n"
                                                         f"{self.ruta['destino']}", parent=self)
        if not nombre:
            return
        nombre = nombre.strip()
        if not nombre or "/" in nombre or "\\" in nombre:
            messagebox.showwarning("Nueva carpeta", "Nombre no válido.")
            return
        self.navegar("destino", self.ruta["destino"], mkd=nombre)

    def _llenar(self, lado, ruta, dirs, files):
        tree = self.trees[lado]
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

    # ---- bucle de refresco de la interfaz
    def tick(self):
        try:
            while True:
                m = self.uiq.get_nowait()
                if m[0] == "log":
                    self._log_ui(m[1])
                elif m[0] == "dir":
                    self.cargando = max(0, self.cargando - 1)
                    self._llenar(m[1], m[2], m[3], m[4])
                    self._refrescar_botones()
                elif m[0] == "direrror":
                    self.cargando = max(0, self.cargando - 1)
                    self.vars[m[1]].set(self.ruta[m[1]])
                    self._refrescar_botones()
                elif m[0] == "estado":
                    t = self.trees["origen"]
                    if t.exists("f:" + m[1]):
                        t.set("f:" + m[1], "estado", m[2])
                elif m[0] == "fin":
                    self.trabajando = False
                    if self.cerrar_al_terminar:
                        self.destroy()
                        return
                    self._refrescar_botones()
                    self.pb_file["value"] = 0
                    messagebox.showinfo("Envío terminado", m[1])
                    self.navegar("destino", self.ruta["destino"])  # ver lo recién enviado
        except queue.Empty:
            pass

        if self.trabajando:
            p = self.transferencia.prog
            n_act, n_tot = self.transferencia.idx
            self.pb_file["value"] = 100 * p["done"] / (p["size"] or 1)
            total_done = self.transferencia.hecho_previo + p["done"]
            self.pb_total["value"] = 100 * total_done / (self.total or 1)
            ahora = time.time()
            if ahora - self.last_t >= 1:
                self.vel = max(0.0, (total_done - self.last_done) / (ahora - self.last_t))
                self.last_t, self.last_done = ahora, total_done
            eta = (self.total - total_done) / self.vel if self.vel > 0 else 0
            self.lbl_file.configure(text=f"Archivo {n_act}/{n_tot}: {p['name']}  "
                                         f"({fmt_size(p['done'])} / {fmt_size(p['size'])})")
            self.lbl_total.configure(text=f"Total: {fmt_size(total_done)} / {fmt_size(self.total)}   "
                                          f"{fmt_size(self.vel)}/s   "
                                          f"Restante: {fmt_dur(eta) if eta else '—'}")
        self.after(300, self.tick)

    # ---- envío
    def enviar_click(self):
        sel = [i[2:] for i in self.trees["origen"].selection() if i.startswith("f:")]
        if not sel:
            messagebox.showinfo("Envío FTP", "Selecciona al menos un archivo en el panel de ORIGEN.\n"
                                             "(Las carpetas no se envían: entra en ellas con doble clic.)")
            return
        items = [(n, self.sizes[n]) for n in sel]
        total = sum(s for _, s in items)
        ext = self.cfg.get("extension", ".mxf")
        src_dir, dst_dir = self.ruta["origen"], self.ruta["destino"]
        origen, destino = self._perfil("origen"), self._perfil("destino")
        if not messagebox.askyesno(
                "Confirmar envío",
                f"{len(items)} archivo(s), {fmt_size(total)}\n\n"
                f"DESDE:  {origen['nombre']} ({origen['host']})  {src_dir}\n"
                f"HACIA:  {destino['nombre']} ({destino['host']})  {dst_dir}\n\n"
                f"Se añadirá la extensión {ext}.\n\n¿Continuar?"):
            return
        self.cancel.clear()
        self.trabajando = True
        self.total = total
        self.last_t, self.last_done, self.vel = time.time(), 0, 0.0
        self._refrescar_botones()
        cfg = {**self.cfg, "origen": origen, "destino": destino}
        self.transferencia = Transferencia(cfg, src_dir, dst_dir, self.cancel, self.uiq.put, self.log)
        threading.Thread(target=self.transferencia.ejecutar, args=(items,), daemon=True).start()

    def cancelar(self):
        if messagebox.askyesno("Cancelar", "¿Cancelar el envío en curso?\n"
                                           "El archivo parcial quedará como .part en el destino "
                                           "y se reanudará la próxima vez."):
            self.cancel.set()
            self.log("Cancelando…")

    def al_cerrar(self):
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
