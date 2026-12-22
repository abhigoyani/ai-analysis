"""Create a customer and print its API key once. Only the key's hash is stored.

Usage (inside the api container):  python -m scripts.create_customer "Customer A"
"""

import sys

from app.crypto import generate_api_key, hash_api_key
from app.db import Base, SessionLocal, engine
from app.models import Customer


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit('usage: python -m scripts.create_customer "Customer name"')
    Base.metadata.create_all(engine)
    api_key = generate_api_key()
    with SessionLocal() as db:
        customer = Customer(name=sys.argv[1], api_key_hash=hash_api_key(api_key))
        db.add(customer)
        db.commit()
        print(f"customer_id={customer.id}")
        print(f"api_key={api_key}   (shown once; store it securely)")


if __name__ == "__main__":
    main()
