# Envío FTP

Aplicación para Windows que transfiere archivos entre servidores FTP o FTPS explícito. Puedes enviar directamente o a través de un intermediario y recibir un resumen por correo.

## Uso básico

1. Abre `dist\EnvioFTP.exe`.
2. En **Ajustes → Conexiones**, crea los perfiles de origen y destino con la dirección IP o el nombre del servidor, el puerto, las credenciales y la carpeta inicial. Pulsa **Probar conexión**.
3. Selecciona un perfil en cada panel. Abre las carpetas con doble clic y pulsa **Actualizar vista** para recargar los listados.
4. Arrastra los archivos de **Origen** a la carpeta de **Destino** o pulsa **Enviar seleccionados** para usar la carpeta abierta.

En ambos paneles puedes crear y renombrar carpetas, y borrar archivos o carpetas vacías. En **Ajustes → Transferencias** puedes elegir la extensión que se añade al nombre. Déjala vacía para conservar el nombre original.

Para llevar los ajustes a otro ordenador, usa **Ajustes → Importar y exportar**. El JSON guarda los perfiles y las preferencias. En el otro equipo, importa el archivo, revisa los ajustes e introduce las contraseñas que necesites antes de pulsar **Guardar ajustes**.

### Enviar desde varias carpetas

Selecciona archivos en **Origen** y pulsa **Añadir a la cola**. Repite desde otras carpetas o perfiles. Abre la carpeta final en **Destino** y pulsa **Cola (…) → Enviar cola…**. Puedes quitar entradas antes de confirmar. La cola utiliza un único destino por lote y se conserva mientras la aplicación esté abierta.

## Correo

En **Ajustes → Correo**, configura el servidor SMTP, el puerto, la seguridad, el remitente y los destinatarios. Pulsa **Enviar correo de prueba** para comprobar la configuración. Para recibir un resumen de cada envío, marca **Avisar al terminar cada lote** y guarda los ajustes.

## Envío por intermediario

1. En el intermediario, crea dos perfiles en Envío FTP, uno para la carpeta FTP de la cola y otro para el destino final. Desde la carpeta del ejecutable, deja en marcha el proceso de entrega con la misma cuenta de Windows que guardó los perfiles:

   ```powershell
   .\EnvioFTP.exe --procesar-cola --intermediario "Cola FTP" --destino "Destino privado"
   ```

2. En el equipo de origen, crea un perfil que apunte a esa misma cola. En **Ajustes → Intermediario**, activa el modo, selecciona el perfil de la cola y escribe el nombre exacto del perfil de destino definido en el intermediario. Puedes indicar también una subcarpeta relativa.

El equipo de origen sube el archivo a la cola. El intermediario lo entrega al destino y publica el resultado.

## Arquitectura

El código se agrupa en [envioftp/](envioftp/). Los módulos compartidos y la configuración están en la raíz del paquete.

| Carpeta | Responsabilidad |
| --- | --- |
| [ui/](envioftp/ui/) | Ventanas y controles de Tkinter |
| [ftp/](envioftp/ftp/) | Conexiones, navegación y copia de archivos |
| [servicios/](envioftp/servicios/) | Cola local, lotes, informes y correo |
| [intermediario/](envioftp/intermediario/) | Protocolo de la cola remota y proceso de entrega |

### Módulos

- [envio_ftp.py](envio_ftp.py) arranca la aplicación o el proceso del intermediario.
- [interfaz.py](envioftp/ui/interfaz.py) y [ajustes_ui.py](envioftp/ui/ajustes_ui.py) contienen los paneles y formularios de Tkinter.
- [cola.py](envioftp/servicios/cola.py) mantiene la cola en memoria, revisa los perfiles y detecta nombres repetidos.
- [cola_ui.py](envioftp/ui/cola_ui.py) muestra los archivos pendientes y permite revisar la cola antes del envío.
- [configuracion.py](envioftp/configuracion.py) guarda los ajustes y las rutas en `%LOCALAPPDATA%\EnvioFTP`. Las contraseñas se guardan en el Administrador de credenciales de Windows.
- [cliente_ftp.py](envioftp/ftp/cliente_ftp.py) gestiona las conexiones y los listados. [archivos_ftp.py](envioftp/ftp/archivos_ftp.py) gestiona la navegación y los cambios en carpetas y archivos.
- [copia_ftp.py](envioftp/ftp/copia_ftp.py) copia un tramo con reanudación, reintentos y cancelación. Tanto el cliente como el intermediario utilizan `MotorCopiaFTP.copiar`.
- [transferencias.py](envioftp/servicios/transferencias.py) coordina el lote y [informes.py](envioftp/servicios/informes.py) prepara el resumen y el correo.
- [modelos.py](envioftp/modelos.py), [validacion.py](envioftp/validacion.py) y [formatos.py](envioftp/formatos.py) reúnen los tipos compartidos, las reglas de rutas y el formato de tamaños y duraciones.
- [relevo.py](envioftp/intermediario/relevo.py) gestiona la cola FTP y [relevo_worker.py](envioftp/intermediario/relevo_worker.py) ejecuta el segundo tramo.
- [notificaciones.py](envioftp/servicios/notificaciones.py) envía los mensajes por SMTP.

Las operaciones FTP se ejecutan en segundo plano. La interfaz recibe [eventos tipados](envioftp/eventos.py) por una cola. Cada panel identifica su consulta vigente para ignorar respuestas de perfiles anteriores. Los valores predeterminados que comparten varios módulos se definen en [constantes.py](envioftp/constantes.py).

## Desarrollo

Con Python 3.13 para Windows y Tkinter, ejecuta desde la raíz del proyecto:

```powershell
python -m pip install -r requirements.txt
python envio_ftp.py
python -m unittest discover -s tests -v
```

Para generar `dist\EnvioFTP.exe`:

```powershell
python -m pip install "pyinstaller>=6.12,<7"
.\compilar.cmd
```
