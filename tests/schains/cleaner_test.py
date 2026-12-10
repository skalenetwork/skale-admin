import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import pytest
from skale import SkaleManager
from skale.skale_manager import spawn_skale_manager_lib
from skale.types.schain import SchainName

from core.chain.runner import get_container_name
from core.config.schain.directory import init_schain_config_dir
from core.manager_cache import ManagerCache
from core.node_config import NodeConfig
from core.schains.cleaner import (
    cleanup_schain,
    delete_bls_keys,
    get_schains_firewall_configs,
    get_schains_on_node,
    monitor,
    remove_config_dir,
    remove_ima_container,
    remove_schain,
    remove_schain_volume,
    remove_skaled_container,
    run_cleaner,
)
from tests.utils import get_schain_struct, run_simple_ima_container, run_simple_skaled_container
from tools.constants import NFT_CHAIN_CONFIG_WILDCARD
from tools.constants.containers import IMA_CONTAINER, SKALED_CONTAINER
from tools.constants.schains import SCHAINS_DIR_PATH
from tools.docker_utils import DockerUtils
from web.models.schain import SChainRecord, mark_schain_deleted, upsert_schain_record

SKALED_CONTAINER_NAME_TEMPLATE = 'sk_skaled_{}'
IMA_CONTAINER_NAME_TEMPLATE = 'sk_ima_{}'

TEST_SCHAIN_NAME_1 = 'schain_cleaner_test1'
TEST_SCHAIN_NAME_2 = 'schain_cleaner_test2'
PHANTOM_SCHAIN_NAME = 'phantom_schain'


@dataclass
class ImaEnv:
    schain_dir: str

    def to_dict(self):
        return {
            'SCHAIN_DIR': self.schain_dir,
        }


def is_container_running(dutils, container_name):
    return dutils.is_container_running(container_name)


@pytest.fixture
def schain_dirs_for_monitor():
    schain_dir_path2 = os.path.join(SCHAINS_DIR_PATH, TEST_SCHAIN_NAME_1)
    schain_dir_path1 = os.path.join(SCHAINS_DIR_PATH, TEST_SCHAIN_NAME_2)
    Path(schain_dir_path1).mkdir(parents=True, exist_ok=True)
    Path(schain_dir_path2).mkdir(parents=True, exist_ok=True)
    try:
        yield
    finally:
        shutil.rmtree(schain_dir_path1, ignore_errors=True)
        shutil.rmtree(schain_dir_path2, ignore_errors=True)


@pytest.fixture
def upsert_db(db):
    for name in [TEST_SCHAIN_NAME_1, TEST_SCHAIN_NAME_2, PHANTOM_SCHAIN_NAME]:
        upsert_schain_record(name)


def test_monitor(
    db, schain_dirs_for_monitor, skale, node_config, dutils, manager_cache: ManagerCache
):
    ensure_schain_removed_mock = mock.Mock()

    ensure_schain_removed_mock = mock.Mock(side_effect=ValueError)
    with mock.patch('core.schains.cleaner.ensure_schain_removed', ensure_schain_removed_mock):
        monitor(skale, node_config, manager_cache=manager_cache, dutils=dutils)

        ensure_schain_removed_mock.assert_any_call(
            skale, TEST_SCHAIN_NAME_1, node_config.id, manager_cache=manager_cache, dutils=dutils
        )
        ensure_schain_removed_mock.assert_any_call(
            skale, TEST_SCHAIN_NAME_2, node_config.id, manager_cache=manager_cache, dutils=dutils
        )

    monitor(skale, node_config, manager_cache=manager_cache, dutils=dutils)
    assert [c.name for c in dutils.client.containers.list(filters={'name': 'sk_skaleds'})] == []


def test_remove_config_dir():
    schain_name = 'temp'
    init_schain_config_dir(schain_name)
    config_dir = os.path.join(SCHAINS_DIR_PATH, schain_name)
    assert os.path.isdir(config_dir)
    remove_config_dir(schain_name)
    assert not os.path.isdir(config_dir)


def test_remove_schain_volume(dutils, schain_config):
    schain_name = schain_config['skaleConfig']['sChain']['schainName']
    dutils.create_data_volume(schain_name)
    assert dutils.is_data_volume_exists(schain_name)
    remove_schain_volume(schain_name, dutils=dutils)
    assert not dutils.is_data_volume_exists(schain_name)


@pytest.fixture
def schain_container(schain_config, ssl_folder, dutils):
    """Creates and removes schain container"""
    schain_name = schain_config['skaleConfig']['sChain']['schainName']
    try:
        run_simple_skaled_container(schain_name, dutils)
        yield schain_name
    finally:
        schain_name = schain_config['skaleConfig']['sChain']['schainName']
        dutils.safe_rm(get_container_name(SKALED_CONTAINER, schain_name), force=True)
        dutils.safe_rm(get_container_name(IMA_CONTAINER, schain_name), force=True)


def test_remove_skaled_container(dutils, schain_config, cleanup_container, cert_key_pair):
    schain_name = schain_config['skaleConfig']['sChain']['schainName']
    run_simple_skaled_container(schain_name, dutils)
    container_name = SKALED_CONTAINER_NAME_TEMPLATE.format(schain_name)
    assert is_container_running(dutils, container_name)
    remove_skaled_container(schain_name, dutils=dutils)
    assert not is_container_running(dutils, container_name)


@pytest.mark.skip('Docker API GA issues need to be resolved')
def test_remove_ima_container(dutils, schain_container):
    schain_name = schain_container
    schain_data = get_schain_struct(schain_name)
    with mock.patch('core.chain.runner.get_ima_env', return_value=ImaEnv(schain_dir='/')):
        run_simple_ima_container(schain_data, dutils)
    container_name = IMA_CONTAINER_NAME_TEMPLATE.format(schain_name)
    assert dutils.is_container_found(container_name)
    remove_ima_container(schain_name, dutils=dutils)
    assert not dutils.is_container_found(container_name)


def test_remove_schain_record():
    SChainRecord.create_table()
    name = 'test'
    SChainRecord.add(name)
    mark_schain_deleted(name)
    record = SChainRecord.to_dict(SChainRecord.get_by_name(name))
    assert record['is_deleted']
    SChainRecord.drop_table()


@pytest.fixture
def invalid_secret_key_file(schain_dirs_for_monitor):
    schain_dir_path1 = os.path.join(SCHAINS_DIR_PATH, TEST_SCHAIN_NAME_1)
    secret_key_filepath = os.path.join(schain_dir_path1, 'secret_key_1.json')
    with open(secret_key_filepath, 'w') as secret_key_file:
        json.dump(None, secret_key_file)
    return


@pytest.fixture
def valid_secret_key_file(schain_dirs_for_monitor):
    schain_dir_path1 = os.path.join(SCHAINS_DIR_PATH, TEST_SCHAIN_NAME_1)
    secret_key_filepath = os.path.join(schain_dir_path1, 'secret_key_0.json')
    with open(secret_key_filepath, 'w') as secret_key_file:
        json.dump({'key_share_name': 'BLS_KEY:SCHAIN_ID:1:NODE_ID:0:DKG_ID:0'}, secret_key_file)
    return


def test_delete_bls_keys(skale, valid_secret_key_file):
    with mock.patch(
        'core.schains.cleaner.SgxClient.delete_bls_key', new=mock.Mock()
    ) as delete_mock:
        delete_bls_keys(skale, TEST_SCHAIN_NAME_1)
        delete_mock.assert_called_with('BLS_KEY:SCHAIN_ID:1:NODE_ID:0:DKG_ID:0')
        assert delete_mock.call_count == 1


def test_delete_bls_keys_with_invalid_secret_key(
    skale, invalid_secret_key_file, valid_secret_key_file
):
    """
    No exception but removing called only for 0 secret key
    secret_key_1.json - invalid, secret_key_2.json not exists
    """
    skale_for_test = spawn_skale_manager_lib(skale)
    skale_for_test.schains.last_rotation_id = lambda x: 2
    with mock.patch(
        'core.schains.cleaner.SgxClient.delete_bls_key', new=mock.Mock()
    ) as delete_mock:
        delete_bls_keys(skale_for_test, TEST_SCHAIN_NAME_1)
        assert delete_mock.call_count == 1


def test_get_schains_on_node(
    schain_dirs_for_monitor, dutils, schain_container, upsert_db, cleanup_schain_dirs_before
):
    schain_name = schain_container
    result = get_schains_on_node(dutils)

    assert set([TEST_SCHAIN_NAME_1, TEST_SCHAIN_NAME_2, PHANTOM_SCHAIN_NAME, schain_name]).issubset(
        set(result)
    )


def test_get_schains_firewall_configs(tmp_path):
    for name in ('skale-foo.conf', 'fair-network.conf', 'tls-ports.conf', 'tls-ports.lock'):
        (tmp_path / name).touch()
    pattern = str(tmp_path / Path(NFT_CHAIN_CONFIG_WILDCARD).name)
    with mock.patch('core.schains.cleaner.NFT_CHAIN_CONFIG_WILDCARD', pattern):
        # node-cli files next to the sChain ones are no chains to clean up
        assert get_schains_firewall_configs() == ['skale-foo']


@mock.patch('core.schains.cleaner.cleanup_firewall_for_schain')
def test_remove_schain(
    cleanup_firewall_for_schain,
    skale: SkaleManager,
    schain_db: SchainName,
    schain_on_contracts: SchainName,
    node_config: NodeConfig,
    dutils: DockerUtils,
    manager_cache: ManagerCache,
):
    schain_name = schain_db
    remove_schain(
        skale,
        node_config.id,
        schain_name,
        msg='Test remove_schain',
        manager_cache=manager_cache,
        dutils=dutils,
    )
    container_name = SKALED_CONTAINER_NAME_TEMPLATE.format(schain_name)
    assert not is_container_running(dutils, container_name)
    schain_dir_path = os.path.join(SCHAINS_DIR_PATH, schain_name)
    assert not os.path.isdir(schain_dir_path)
    record = SChainRecord.get_by_name(schain_name)
    assert record.is_deleted is True


@mock.patch('core.schains.cleaner.cleanup_firewall_for_schain')
def test_cleanup_schain(
    cleanup_firewall_rules,
    schain_db,
    node_config,
    schain_on_contracts,
    estate,
    dutils,
    secret_key,
):
    schain_name = schain_db
    schain_dir_path = os.path.join(SCHAINS_DIR_PATH, schain_name)
    assert os.path.isdir(schain_dir_path)
    cleanup_schain(
        node_config.id,
        schain_name,
        sync_agent_ranges=[],
        last_dkg_successful=True,
        rotation_id=0,
        estate=estate,
        dutils=dutils,
    )

    container_name = SKALED_CONTAINER_NAME_TEMPLATE.format(schain_name)
    assert not is_container_running(dutils, container_name)
    schain_dir_path = os.path.join(SCHAINS_DIR_PATH, schain_name)
    assert not os.path.isdir(schain_dir_path)
    record = SChainRecord.get_by_name(schain_name)
    assert record.is_deleted is True


@mock.patch('core.schains.cleaner.cleanup_firewall_for_schain')
def test_cleanup_schain_retries_while_nginx_keeps_ports(
    cleanup_firewall_rules,
    schain_db,
    node_config,
    schain_on_contracts,
    estate,
    dutils,
    secret_key,
):
    schain_name = schain_db
    schain_dir_path = os.path.join(SCHAINS_DIR_PATH, schain_name)
    options = {
        'sync_agent_ranges': [],
        'last_dkg_successful': True,
        'rotation_id': 0,
        'estate': estate,
        'dutils': dutils,
    }
    with mock.patch('core.schains.cleaner.ChainProxyManager.remove', return_value=False):
        cleanup_schain(node_config.id, schain_name, **options)
    # the dir and the record keep the chain on the node, so the next run finds it again
    assert os.path.isdir(schain_dir_path)
    assert SChainRecord.get_by_name(schain_name).is_deleted is False
    cleanup_firewall_rules.assert_not_called()

    cleanup_schain(node_config.id, schain_name, **options)
    assert not os.path.isdir(schain_dir_path)
    assert SChainRecord.get_by_name(schain_name).is_deleted is True
    cleanup_firewall_rules.assert_called_once_with(schain_name)


def test_run_cleaner_passes_only_node_config_to_the_process(node_config: NodeConfig):
    with mock.patch('core.schains.cleaner.FORK_CONTEXT') as fork_context:
        run_cleaner(node_config)
    fork_context.Process.assert_called_once()
    assert fork_context.Process.call_args.kwargs['args'] == (node_config,)
