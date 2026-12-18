# Envío FTP

Abre `dist\EnvioFTP.exe` en Windows. En **Ajustes → Conexiones**, añade los servidores que vayas a utilizar. Cada panel permite elegir un perfil y abrir carpetas con doble clic, con la flecha para subir o escribiendo la ruta y pulsando Intro.

Pulsa **Actualizar vista** en la barra superior para recargar las carpetas abiertas. Si usas un intermediario, se recarga el origen.

Puedes arrastrar uno o varios archivos desde **Origen** hasta la lista de **Destino**. Suéltalos sobre una subcarpeta para enviar allí, o en el fondo de la lista para usar la carpeta abierta. Para enviar a la carpeta abierta también puedes pulsar **Enviar seleccionados**. La confirmación muestra la ruta antes de iniciar el envío.

Los paneles **Origen** y **Destino** cuentan con **Nueva carpeta…**, **Renombrar carpeta…** y **Eliminar…**. Para renombrar, selecciona una carpeta. Para borrar, selecciona los archivos o carpetas vacías y confirma el servidor y la ruta. Los permisos dependen del servidor FTP.

En **Ajustes → Correo**, activa el aviso al terminar cada lote y configura el servidor SMTP y los destinatarios. El botón **Enviar correo de prueba** envía un mensaje a esos destinatarios. En **Transferencias** puedes cambiar la extensión que se añade a los archivos y el número de intentos.

## Enviar a través de un intermediario

El envío directo es el modo predeterminado. Para acceder a un destino privado, configura una carpeta FTP dedicada a la cola en el intermediario. El equipo de origen necesita acceso a esa carpeta con permiso de escritura. El proceso de entrega necesita acceso a la misma carpeta para leer y retirar los archivos de la cola, y acceso FTP al destino privado.

1. **En el intermediario**, abre EnvioFTP y crea un perfil para la carpeta de la cola y otro para el destino privado. Introduce la IP o el nombre de cada servidor en **Dirección IP o nombre del servidor**. La carpeta inicial del perfil privado será la raíz permitida de las entregas. Cierra la ventana y ejecuta el proceso con la misma cuenta de Windows que guardó los perfiles.

   ```powershell
   .\EnvioFTP.exe --procesar-cola --intermediario "Cola FTP" --destino "Destino privado"
   ```

   Usa un proceso por cola. Puedes repetir `--destino` para habilitar varios perfiles de destino. El proceso registra su actividad en `%LOCALAPPDATA%\EnvioFTP\intermediario.log`.

2. **En el equipo de origen**, guarda un perfil FTP que apunte a esa misma carpeta de la cola. En **Ajustes → Intermediario**, activa el envío por intermediario, selecciona el perfil de la cola y escribe el nombre exacto del perfil privado en **Nombre del perfil de destino**. Puedes indicar una subcarpeta relativa que ya exista dentro de la raíz permitida. Si la dejas vacía, se usa la raíz.

3. Envía los archivos desde **Origen**. La aplicación sube cada archivo a la cola y espera la confirmación del segundo tramo. Durante este modo, **Destino** muestra la ruta configurada para la entrega. Para explorar y gestionar carpetas del destino privado, abre la aplicación desde el intermediario.

Si se agota la espera, la aplicación comunica que la entrega sigue pendiente. El proceso del intermediario puede completarla después. Al confirmar una entrega, el proceso retira la copia temporal de la cola y deja su resultado para que el cliente pueda consultarlo.

Los ajustes, el registro y las últimas carpetas se guardan en `%LOCALAPPDATA%\EnvioFTP`. Las contraseñas se guardan en el Administrador de credenciales de Windows. Si ya usabas la versión anterior, coloca su `config.json` junto al ejecutable antes del primer arranque para importar sus datos. El archivo anterior se conserva y puede contener contraseñas en texto claro.

Los envíos nuevos usan archivos parciales asociados al servidor y la carpeta de origen. Si tienes un `.part` de la versión anterior, vuelve a iniciar ese envío para que se cree un parcial con la identificación del origen.

## Ejecutar desde el código o regenerar el ejecutable

Con Python 3.13 para Windows, incluido Tkinter, ejecuta desde PowerShell:

```powershell
python -m pip install -r requirements.txt
python envio_ftp.py
```

Para empaquetar el ejecutable:

```powershell
python -m pip install "pyinstaller>=6.12,<7"
.\compilar.cmd
```
