import time,logging
import app.main
from app.operations import generate
if __name__=="__main__":
    while True:
        try:generate()
        except Exception:logging.exception("Falha na geração preventiva")
        time.sleep(60)
