import datetime

import pytest
from flask import Flask

from tests.utils import get_bp_data
from web.helper import get_api_url
from web.routes.ssl import ssl_bp

BLUEPRINT_NAME = 'ssl'


@pytest.fixture
def skale_bp():
    app = Flask(__name__)
    app.register_blueprint(ssl_bp)
    with app.test_client() as client:
        yield client


@pytest.fixture
def bad_cert(cert_key_pair):
    cert, key = cert_key_pair
    with open(cert, 'w') as cert_file:
        cert_file.write('WRONG CERT')
    yield cert, key


def test_status(skale_bp, cert_key_pair):
    dt = datetime.datetime.now() + datetime.timedelta(days=365)
    year = dt.strftime('%Y')
    month = dt.strftime('%m')
    day = dt.strftime('%d')
    expire_day_line = f'{year}-{month}-{day}'
    data = get_bp_data(skale_bp, get_api_url(BLUEPRINT_NAME, 'status'))
    print(expire_day_line, data['payload']['expiration_date'])
    assert data['status'] == 'ok'
    assert data['payload']['issued_to'] is None
    assert data['payload']['expiration_date'].startswith(expire_day_line)


def test_status_bad_cert(skale_bp, bad_cert):
    data = get_bp_data(skale_bp, get_api_url(BLUEPRINT_NAME, 'status'))
    assert data['status'] == 'error'
    assert data['payload'] == 'Certificates have invalid format'
