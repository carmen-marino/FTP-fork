# Envío FTP

Abre `dist\EnvioFTP.exe` en Windows. En **Ajustes → Conexiones**, añade los servidores que vayas a utilizar. Cada panel permite elegir un perfil y abrir carpetas con doble clic, con la flecha para subir o escribiendo la ruta y pulsando Intro. Selecciona los archivos de origen y abre la carpeta de destino antes de pulsar **Enviar seleccionados**.

En **Ajustes → Correo**, activa el aviso al terminar cada lote y configura el servidor SMTP y los destinatarios. El botón **Enviar correo de prueba** envía un mensaje a esos destinatarios. En **Transferencias** puedes cambiar la extensión que se añade a los archivos y el número de intentos.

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
