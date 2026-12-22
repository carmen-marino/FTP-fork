"""Construye y envía mensajes de texto por SMTP."""

import smtplib
import ssl
from email.message import EmailMessage


def enviar_correo(cfg, asunto, cuerpo, timeout=60):
    """Envía un mensaje con TLS negociado al conectar o mediante STARTTLS."""
    msg = EmailMessage()
    msg["From"] = cfg["from"]
    msg["To"] = ", ".join(cfg["to"])
    msg["Subject"] = asunto
    msg.set_content(cuerpo)
    ctx = ssl.create_default_context()
    if cfg.get("modo", "starttls") == "ssl":
        s = smtplib.SMTP_SSL(cfg["host"], int(cfg["port"]), context=ctx, timeout=timeout)
    else:
        s = smtplib.SMTP(cfg["host"], int(cfg["port"]), timeout=timeout)
    try:
        if cfg.get("modo", "starttls") != "ssl":
            s.starttls(context=ctx)
        # El usuario se puede omitir si el servidor permite el envío desde este equipo.
        if cfg.get("user"):
            s.login(cfg["user"], cfg.get("password", ""))
        rechazados = s.send_message(msg)
        if rechazados:
            raise RuntimeError(f"El servidor rechazó estos destinatarios: {', '.join(rechazados)}")
    finally:
        try:
            s.quit()
        except Exception:
            s.close()
