#   -*- coding: utf-8 -*-
#
#   This file is part of SKALE Admin
#
#   Copyright (C) 2019 SKALE Labs
#
#   This program is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published by
#   the Free Software Foundation, either version 3 of the License, or
#   (at your option) any later version.
#
#   This program is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty of
#   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#   GNU Affero General Public License for more details.
#
#   You should have received a copy of the GNU Affero General Public License
#   along with this program.  If not, see <https://www.gnu.org/licenses/>.

import logging
import os

from cryptography import x509
from cryptography.x509.oid import NameOID
from flask import Blueprint, request

from core.chain.ssl import is_ssl_folder_empty
from tools.constants import SSL_CERTIFICATES_FILEPATH
from web.helper import construct_err_response, construct_ok_response, get_api_url

logger = logging.getLogger(__name__)

CERTS_HAS_INVALID_FORMAT = 'Certificates have invalid format'

BLUEPRINT_NAME = 'ssl'


def cert_from_file(cert_filepath):
    if not os.path.isfile(cert_filepath):
        return None
    with open(cert_filepath, 'rb') as cert_file:
        return cert_file.read()


def get_cert_info(cert):
    try:
        crypto_cert = x509.load_pem_x509_certificate(cert)
        common_names = crypto_cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        issued_to = common_names[0].value if common_names else None
        expiration_date = crypto_cert.not_valid_after_utc.strftime('%Y-%m-%dT%H:%M:%S')
    except Exception as err:
        logger.exception('Error during parsing certs')
        return 'error', {'msg': err}
    return 'ok', {'issued_to': issued_to, 'expiration_date': expiration_date}


ssl_bp = Blueprint(BLUEPRINT_NAME, __name__)


@ssl_bp.route(get_api_url(BLUEPRINT_NAME, 'status'), methods=['GET'])
def status():
    logger.debug(request)
    if is_ssl_folder_empty():
        return construct_ok_response(data={'is_empty': True})

    cert_filepath = os.path.join(SSL_CERTIFICATES_FILEPATH, 'ssl_cert')
    cert = cert_from_file(cert_filepath)
    status, info = get_cert_info(cert)
    if status == 'error':
        return construct_err_response(msg=CERTS_HAS_INVALID_FORMAT)
    else:
        return construct_ok_response(
            data={'issued_to': info['issued_to'], 'expiration_date': info['expiration_date']}
        )
