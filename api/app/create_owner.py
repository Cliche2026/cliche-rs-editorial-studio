"""Create (or reset the password of) the Client Owner account from the server terminal.
The password is typed hidden and never appears in chat, shell history or the process list.
  docker compose ... exec api python -m app.create_owner"""
import getpass
import sys

from . import db
from .security import hash_password


def main() -> None:
    email = input("E-pošta vlasnika: ").strip().lower()
    name = input("Ime (prikazuje se u Studiju): ").strip() or "Vlasnik"
    while True:
        pw = getpass.getpass("Lozinka (najmanje 12 znakova, ne prikazuje se dok kucaš): ")
        if len(pw) < 12:
            print("Prekratko, pokušaj ponovo.")
            continue
        if getpass.getpass("Ponovi lozinku: ") != pw:
            print("Lozinke se ne poklapaju, pokušaj ponovo.")
            continue
        break
    row = db.one("select id, role from app_users where email = %s", [email])
    if row and row["role"] != "owner":
        sys.exit("Ova e-pošta već postoji sa drugom ulogom; ništa nije promenjeno.")
    if row:
        db.exec("update app_users set password_hash = %s, name = %s, active = true, token_version = token_version + 1 where id = %s",
                [hash_password(pw), name, row["id"]])
        db.audit("system", None, "owner.password_reset_cli", "user", str(row["id"]))
        print("Lozinka vlasnika je promenjena.")
    else:
        r = db.one("insert into app_users(email, name, password_hash, role) values (%s,%s,%s,'owner') returning id",
                   [email, name, hash_password(pw)])
        db.audit("system", None, "owner.created_cli", "user", str(r["id"]))
        print("Nalog vlasnika je napravljen. Posle prve prijave uključi dvostepenu potvrdu u Podešavanja → Bezbednost.")


if __name__ == "__main__":
    main()
