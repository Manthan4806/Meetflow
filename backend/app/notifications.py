
def send_email(to_email: str, subject: str, body: str) -> bool:
    import os
    import smtplib
    from email.message import EmailMessage

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "465"))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    from_email = os.getenv("FROM_EMAIL", smtp_user)

    if not all([smtp_host, smtp_user, smtp_password, from_email]):
        print("Email notifications are not configured.")
        return False

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = from_email
    message["To"] = to_email
    message.set_content(body)

    try:
        with smtplib.SMTP_SSL(
            smtp_host, smtp_port, timeout=20
        ) as server:
            server.login(smtp_user, smtp_password)
            server.send_message(message)

        return True

    except Exception as e:
        print(f"Email notification failed: {type(e).__name__}: {e}")
        return False
