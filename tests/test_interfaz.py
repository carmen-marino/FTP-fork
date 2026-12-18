"""Comprueba las acciones de los paneles con conexiones FTP simuladas."""

from ftplib import error_perm
import unittest
from unittest.mock import Mock, call, patch

from configuracion import configuracion_vacia
from interfaz import App


class PanelesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("interfaz.leer_rutas", return_value={}))
        self.enterContext(patch("interfaz.guardar_rutas"))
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
        self.origen.event_generate(
            evento, x=x - self.origen.winfo_rootx(), y=y - self.origen.winfo_rooty(), rootx=x, rooty=y,
        )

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

        with patch("interfaz.messagebox.askyesno", return_value=False) as confirmar, patch("interfaz.threading.Thread") as hilo:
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
        with patch("interfaz.conectar", return_value=ftp) as conectar, patch.object(self.app, "log"):
            self.app._gestion_worker("destino", perfil, "/destino", "eliminar", ("d:entregas", "f:a.txt.mxf"), None)
        conectar.assert_called_once_with(perfil, "/destino", timeout=30)
        ftp.delete.assert_called_once_with("a.txt.mxf")
        ftp.rmd.assert_called_once_with("entregas")
        ftp.quit.assert_called_once()
        self.assertEqual(
            self.app.uiq.get_nowait(),
            ("gestion", "destino", "/destino", "/destino", ["entregas: 550 La carpeta no está vacía"]),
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
        with patch("interfaz.conectar", return_value=ftp), patch(
            "interfaz.listar_dir", return_value=(["carpeta"], [("ocupado", 2)]),
        ):
            self.app._gestion_worker("origen", perfil, "/origen", "renombrar", ("d:carpeta",), "ocupado")
        ftp.rename.assert_not_called()
        self.assertEqual(
            self.app.uiq.get_nowait(),
            ("gestion", "origen", "/origen", "/origen", ["Ya existe «ocupado» en /origen."]),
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


if __name__ == "__main__":
    unittest.main()
