"""Comprueba las acciones de los paneles con conexiones FTP simuladas."""

from ftplib import error_perm
import unittest
from unittest.mock import Mock, call, patch

from envioftp.eventos import DirectorioCargado, ErrorDirectorio, GestionTerminada, LoteTerminado
from envioftp.ui.ajustes_ui import Ajustes
from envioftp.ui.cola_ui import ColaEnvios
from envioftp.configuracion import configuracion_vacia
from envioftp.ui.interfaz import App


class PanelesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("envioftp.ui.interfaz.leer_rutas", return_value={}))
        self.enterContext(patch("envioftp.ui.interfaz.guardar_rutas"))
        self.enterContext(patch.object(App, "abrir_ajustes"))
        self.app = App(configuracion_vacia(), None)
        self.addCleanup(self._cerrar)
        for lado in ("origen", "destino"):
            self.app.cfg["conexiones"][lado] = {"nombre": lado.capitalize(), "host": f"{lado}.test"}
            self.app.cfg["seleccion"][lado] = lado
        self.app._llenar("origen", "/origen", ["carpeta"], [("a.txt", 3), ("b.txt", 8)])
        self.app._llenar("destino", "/destino", ["entregas"], [])
        self.app.update()
        self.origen = self.app.trees["origen"]
        self.destino = self.app.trees["destino"]
        self.enviar = self.enterContext(patch.object(self.app, "_enviar"))

    def _cerrar(self):
        for tarea in self.app.tk.call("after", "info"):
            self.app.after_cancel(tarea)
        self.app.destroy()

    @staticmethod
    def _punto(tree, fila):
        x, y, ancho, alto = tree.bbox(fila, "nombre")
        return tree.winfo_rootx() + x + ancho // 2, tree.winfo_rooty() + y + alto // 2

    def _evento(self, evento, punto):
        x, y = punto
        # Los eventos son simulados. Aísla la prueba de las ventanas abiertas en el escritorio.
        seccion = next((
            arbol for arbol in (self.origen, self.destino)
            if arbol.winfo_rootx() <= x < arbol.winfo_rootx() + arbol.winfo_width()
            and arbol.winfo_rooty() <= y < arbol.winfo_rooty() + arbol.winfo_height()
        ), None)
        with patch.object(self.app, "winfo_containing", return_value=seccion):
            self.origen.event_generate(
                evento, x=x - self.origen.winfo_rootx(), y=y - self.origen.winfo_rooty(), rootx=x, rooty=y,
            )

    def test_destino_pendiente_no_bloquea_ajustes_ni_origen(self):
        self.app.ids = ["origen", "destino"]
        with patch("envioftp.ui.interfaz.threading.Thread"):
            self.app.navegar("destino", "/otra")
        self.assertTrue(self.app.btn_ajustes.instate(["!disabled"]))
        self.assertTrue(self.app.selectores["destino"].instate(["readonly", "!disabled"]))
        self.assertTrue(self.app.btn_encolar.instate(["!disabled"]))
        self.assertTrue(self.app.btn_enviar.instate(["disabled"]))
        self.assertFalse(self.app._puede_gestionar("destino"))
        self.assertTrue(self.app._puede_gestionar("origen"))

    def test_respuesta_del_perfil_anterior_se_descarta(self):
        with patch("envioftp.ui.interfaz.threading.Thread"):
            self.app.navegar("origen", "/anterior")
            anterior = self.app.consultas["origen"]
            self.app.cfg["seleccion"]["origen"] = "destino"
            self.app._abrir_perfil("origen")
        actual = self.app.consultas["origen"]
        self.app.uiq.put(DirectorioCargado("origen", anterior, "/anterior", [], []))
        self.app.tick()
        self.assertIs(self.app.consultas["origen"], actual)
        self.assertFalse(self.app.cargado["origen"])
        self.app.uiq.put(DirectorioCargado("origen", actual, "/nueva", [], []))
        self.app.tick()
        self.assertEqual(self.app.ruta["origen"], "/nueva")
        self.assertNotIn("origen", self.app.consultas)

    def test_error_de_origen_con_destino_pendiente_permite_cambiar_perfiles(self):
        self.app.ids = ["origen", "destino"]
        with patch("envioftp.ui.interfaz.threading.Thread"):
            self.app._abrir_perfil("origen")
            self.app._abrir_perfil("destino")
        consulta = self.app.consultas["origen"]
        self.app.uiq.put(ErrorDirectorio("origen", consulta, "/", "Conexión rechazada"))
        with patch.object(self.app, "log"):
            self.app.tick()
        self.assertTrue(self.app.btn_ajustes.instate(["!disabled"]))
        self.assertTrue(self.app.selectores["origen"].instate(["!disabled"]))
        self.assertTrue(self.app.selectores["destino"].instate(["!disabled"]))
        self.assertTrue(self.app.btn_enviar.instate(["disabled"]))
        self.assertEqual(set(self.app.consultas), {"destino"})

    def test_fin_de_lote_libera_la_interfaz(self):
        self.app.trabajando = True
        self.app.transferencia = Mock(dst_dir="/destino")
        self.app._refrescar_botones()
        self.app.uiq.put(LoteTerminado("Fallo en el informe", []))
        with patch("envioftp.ui.interfaz.messagebox.showinfo"), patch.object(self.app, "navegar"):
            self.app.tick()
        self.assertFalse(self.app.trabajando)
        self.assertTrue(self.app.btn_ajustes.instate(["!disabled"]))

    def test_arrastre_multiple_a_subcarpeta(self):
        self.origen.selection_set("f:a.txt", "f:b.txt")
        self._evento("<ButtonPress-1>", self._punto(self.origen, "f:a.txt"))
        punto = self._punto(self.destino, "d:entregas")
        self._evento("<B1-Motion>", punto)
        self.assertIn("soltar", self.destino.item("d:entregas", "tags"))
        self._evento("<ButtonRelease-1>", punto)
        self.enviar.assert_called_once_with(("f:a.txt", "f:b.txt"), "/destino/entregas")
        self.assertNotIn("soltar", self.destino.item("d:entregas", "tags"))

    def test_arrastre_al_fondo_usa_la_carpeta_abierta(self):
        self._evento("<ButtonPress-1>", self._punto(self.origen, "f:b.txt"))
        punto = self.destino.winfo_rootx() + 10, self.destino.winfo_rooty() + self.destino.winfo_height() - 12
        self._evento("<B1-Motion>", punto)
        self._evento("<ButtonRelease-1>", punto)
        self.enviar.assert_called_once_with(("f:b.txt",), "/destino")

    def test_soltar_fuera_del_destino_no_envia(self):
        self._evento("<ButtonPress-1>", self._punto(self.origen, "f:a.txt"))
        self._evento("<B1-Motion>", self._punto(self.destino, "d:entregas"))
        self._evento("<B1-Motion>", self._punto(self.origen, "f:b.txt"))
        self._evento("<ButtonRelease-1>", self._punto(self.origen, "f:b.txt"))
        self.enviar.assert_not_called()
        self.assertNotIn("soltar", self.destino.item("d:entregas", "tags"))
        self.assertEqual(self.origen.cget("cursor"), "")

    def test_carpeta_de_origen_no_se_arrastra(self):
        self._evento("<ButtonPress-1>", self._punto(self.origen, "d:carpeta"))
        punto = self._punto(self.destino, "d:entregas")
        self._evento("<B1-Motion>", punto)
        self._evento("<ButtonRelease-1>", punto)
        self.enviar.assert_not_called()

    def test_eliminar_requiere_confirmacion_y_usa_el_destino_actual(self):
        perfil = self.app.cfg["conexiones"]["destino"]
        self.destino.insert("", "end", iid="f:a.txt.mxf")
        self.destino.selection_set("f:a.txt.mxf")
        self.app.update()
        boton = self.app.botones_gestion["destino"][2]
        self.assertFalse(boton.instate(["disabled"]))

        with patch("envioftp.ui.interfaz.messagebox.askyesno", return_value=False) as confirmar, patch("envioftp.ui.interfaz.threading.Thread") as hilo:
            boton.invoke()
            self.assertIn("/destino", confirmar.call_args.args[1])
            self.assertIn("a.txt.mxf", confirmar.call_args.args[1])
            self.assertEqual(confirmar.call_args.kwargs["default"], "no")
            hilo.assert_not_called()
            confirmar.return_value = True
            boton.invoke()
            self.assertEqual(
                hilo.call_args.kwargs["args"],
                ("destino", perfil, "/destino", "eliminar", ("f:a.txt.mxf",), None),
            )
            hilo.return_value.start.assert_called_once()

    def test_eliminar_no_se_habilita_para_la_fila_subir(self):
        self.destino.insert("", "end", iid="f:a.txt.mxf")
        self.destino.selection_set("up", "f:a.txt.mxf")
        self.app.update()
        self.assertTrue(self.app.botones_gestion["destino"][2].instate(["disabled"]))

    def test_eliminar_informa_del_borrado_parcial(self):
        perfil = {"nombre": "Pruebas"}
        ftp = Mock()
        ftp.pwd.return_value = "/destino"
        ftp.rmd.side_effect = error_perm("550 La carpeta no está vacía")
        with patch("envioftp.ftp.archivos_ftp.conectar", return_value=ftp) as conectar, patch.object(self.app, "log"):
            self.app._gestion_worker("destino", perfil, "/destino", "eliminar", ("d:entregas", "f:a.txt.mxf"), None)
        conectar.assert_called_once_with(perfil, "/destino", timeout=30)
        ftp.delete.assert_called_once_with("a.txt.mxf")
        ftp.rmd.assert_called_once_with("entregas")
        ftp.quit.assert_called_once()
        self.assertEqual(
            self.app.uiq.get_nowait(),
            GestionTerminada("destino", "/destino", "/destino", ["entregas: 550 La carpeta no está vacía"]),
        )

    def test_carpetas_de_origen_activan_renombrar_y_eliminar(self):
        self.origen.selection_set("d:carpeta")
        self.app.update()
        crear, renombrar, eliminar = self.app.botones_gestion["origen"]
        self.assertTrue(all(boton.instate(["!disabled"]) for boton in (crear, renombrar, eliminar)))
        with patch.object(self.app, "_pedir_nombre_carpeta", return_value="renombrada"), patch.object(
            self.app, "_iniciar_gestion",
        ) as iniciar:
            renombrar.invoke()
        iniciar.assert_called_once_with("origen", "renombrar", ("d:carpeta",), "renombrada")

    def test_renombrar_no_reemplaza_una_entrada_existente(self):
        perfil = {"nombre": "Pruebas"}
        ftp = Mock()
        ftp.pwd.return_value = "/origen"
        with patch("envioftp.ftp.archivos_ftp.conectar", return_value=ftp), patch(
            "envioftp.ftp.archivos_ftp.listar_dir", return_value=(["carpeta"], [("ocupado", 2)]),
        ):
            self.app._gestion_worker("origen", perfil, "/origen", "renombrar", ("d:carpeta",), "ocupado")
        ftp.rename.assert_not_called()
        self.assertEqual(
            self.app.uiq.get_nowait(),
            GestionTerminada("origen", "/origen", "/origen", ["Ya existe «ocupado» en /origen."]),
        )

    def test_relevo_no_abre_sesion_ftp_al_destino_privado(self):
        for perfil in self.app.cfg["conexiones"].values():
            perfil["port"] = 21
        self.app.cfg["relevo"].update(activo=True, perfil="origen", destino="Privado", ruta="remota")
        with patch.object(self.app, "_abrir_perfil") as abrir:
            self.app._cargar_perfiles()
        abrir.assert_called_once_with("origen")
        self.assertEqual(self.app.vars["destino"].get(), "remota")
        self.assertTrue(self.app.selectores["destino"].instate(["disabled"]))

    def test_actualizar_vista_recarga_las_carpetas_abiertas(self):
        self.app._refrescar_botones()
        with patch.object(self.app, "navegar") as navegar:
            self.app.btn_actualizar.invoke()
        self.assertEqual(navegar.call_args_list, [call("origen", "/origen"), call("destino", "/destino")])

    def test_actualizar_vista_en_relevo_recarga_el_origen(self):
        self.app.cfg["relevo"]["activo"] = True
        self.app._refrescar_botones()
        with patch.object(self.app, "navegar") as navegar:
            self.app.btn_actualizar.invoke()
        navegar.assert_called_once_with("origen", "/origen")

    def test_actualizar_conserva_los_archivos_seleccionados_que_siguen_en_la_carpeta(self):
        self.origen.selection_set("f:a.txt", "f:b.txt")
        self.app._llenar("origen", "/origen", ["carpeta"], [("a.txt", 3), ("nuevo.txt", 6)])
        self.assertEqual(self.origen.selection(), ("f:a.txt",))
        self.assertTrue(self.origen.exists("f:nuevo.txt"))

    def test_cola_mantiene_los_archivos_al_cambiar_de_carpeta(self):
        self.origen.selection_set("f:a.txt")
        self.app.encolar_seleccion()
        self.app.encolar_seleccion()
        self.app._llenar("origen", "/otra", [], [("c.txt", 12)])
        self.origen.selection_set("f:c.txt")
        self.app.encolar_seleccion()

        with patch.object(self.app, "_enviar_lote") as enviar:
            self.app._enviar_cola("/destino")
        items, destino = enviar.call_args.args
        self.assertEqual([(a.ruta, a.nombre) for a in items], [("/origen", "a.txt"), ("/otra", "c.txt")])
        self.assertEqual(destino, "/destino")
        self.assertTrue(enviar.call_args.kwargs["desde_cola"])

    def test_quitar_desde_la_ventana_actualiza_la_cola(self):
        self.origen.selection_set("f:a.txt", "f:b.txt")
        self.app.encolar_seleccion()
        ventana = ColaEnvios(self.app, self.app.cola_envios, "/destino")
        self.addCleanup(ventana.destroy)
        ventana.tabla.selection_set("0")
        ventana._quitar()
        self.assertEqual([a.nombre for a in self.app.cola_envios], ["b.txt"])
        self.assertEqual(len(ventana.tabla.get_children()), 1)

    def test_cola_detecta_archivos_con_el_mismo_nombre_de_destino(self):
        for ruta in ("/primera", "/segunda"):
            self.app._llenar("origen", ruta, [], [("video", 8)])
            self.origen.selection_set("f:video")
            self.app.encolar_seleccion()
        with patch("envioftp.ui.interfaz.messagebox.showwarning") as aviso, patch.object(self.app, "_enviar_lote") as enviar:
            self.app._enviar_cola("/destino")
        aviso.assert_called_once()
        enviar.assert_not_called()
        self.assertEqual(len(self.app.cola_envios), 2)

    def test_importacion_rellena_ajustes_y_espera_a_guardar(self):
        almacen = Mock()
        datos = configuracion_vacia()
        datos.update(extension=".txt", reintentos=2)
        datos["conexiones"]["privado"] = {"nombre": "Privado", "host": "ftp.test"}
        datos["relevo"].update(activo=True, perfil="privado", destino="Destino FTP", ruta="archivo")
        almacen.importar.return_value = datos
        dialogo = Ajustes(self.app, self.app.cfg, almacen)
        with patch("envioftp.ui.ajustes_ui.filedialog.askopenfilename", return_value="ajustes.json"):
            dialogo.importar()

        self.assertEqual(dialogo.envios_vars["extension"].get(), ".txt")
        self.assertEqual(dialogo.relevo_nombre.get(), "Privado")
        self.assertEqual(dialogo.relevo_vars["ruta"].get(), "archivo")
        almacen.guardar.assert_not_called()
        dialogo.guardar()
        almacen.guardar.assert_called_once()
        self.assertTrue(dialogo.resultado["relevo"]["activo"])


if __name__ == "__main__":
    unittest.main()
