import os
from functools import lru_cache

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import ServerSelectionTimeoutError

load_dotenv()


@lru_cache(maxsize=1)
def get_db() -> Database:
    uri     = os.environ.get("MONGO_URI", "mongodb://localhost:27017")
    db_name = os.environ.get("DB_NAME", "fcc_dataset")
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        client.admin.command("ping")
        print(f"[DB] Conectado → {db_name}")
        return client[db_name]
    except ServerSelectionTimeoutError:
        print(f"[DB] ERRO: não foi possível conectar em {uri}")
        print("     Verifique MONGO_URI no arquivo .env e se o MongoDB está rodando.")
        raise
