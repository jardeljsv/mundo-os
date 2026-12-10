from getpass import getpass
from app.main import db, password_hash

def main():
    name=input("Empresa: ").strip()
    email=input("E-mail administrador: ").strip().lower()
    user=input("Nome administrador: ").strip()
    password=getpass("Senha (mínimo 12 caracteres): ")
    if not all((name,email,user)) or "@" not in email or len(password)<12 or len(password)>128 or password!=getpass("Confirme a senha: "):
        raise SystemExit("Dados inválidos")
    with db() as c:
        company=c.execute("INSERT INTO companies(name) VALUES(%s) RETURNING id",(name,)).fetchone()
        c.execute("INSERT INTO users(company_id,name,email,password_hash,role) VALUES(%s,%s,%s,%s,'admin')",(company["id"],user,email,password_hash(password)))
    print("Administrador criado.")
if __name__=="__main__":
    main()
