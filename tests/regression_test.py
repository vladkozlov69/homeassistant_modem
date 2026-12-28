# Copyright (c) 2026 Vladimir Kozlov <vkozloff@gmail.com>
# SPDX-License-Identifier: MIT

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from homeassistant.const import CONF_NAME

from mm_modem.binary_sensor import GsmModemSensor, LteConnectionSensor
from mm_modem.const import (
    CONF_CONNECTION_NAME,
    CONF_REMOVE_INCOMING_SMS,
    DOMAIN,
    EVT_SMS_FORGET,
    MODEM_GATEWAY,
)
from mm_modem.gateway import Gateway
from mm_modem.sensor import GsmModemSmsSensor
from mm_modem.sms_message import SmsMessage


class GatewayFixesTest(unittest.TestCase):
    def test_get_config_value_from_mapping(self):
        gateway = Gateway({CONF_NAME: "Modem", CONF_CONNECTION_NAME: "Unite"}, None)
        self.assertEqual(gateway._get_config_value(CONF_NAME), "Modem")
        self.assertEqual(gateway._get_config_value(CONF_CONNECTION_NAME), "Unite")
        self.assertIsNone(gateway._get_config_value("missing"))

    def test_get_config_value_from_config_entry_like(self):
        config_entry = SimpleNamespace(data={CONF_NAME: "Modem"}, options={CONF_CONNECTION_NAME: "LTE"})
        gateway = Gateway(config_entry, None)
        self.assertEqual(gateway._get_config_value(CONF_NAME), "Modem")
        self.assertEqual(gateway._get_config_value(CONF_CONNECTION_NAME), "LTE")

    def test_config_entry_options_override_imported_data(self):
        gateway = Gateway(
            SimpleNamespace(
                data={CONF_CONNECTION_NAME: "Old LTE"},
                options={CONF_CONNECTION_NAME: "New LTE"},
            ),
            None,
        )
        self.assertEqual(gateway._get_connection_name(), "New LTE")

    def test_get_lte_state_matches_active_connection_name(self):
        import gi.repository.NM as NM

        gateway = Gateway({CONF_CONNECTION_NAME: "Unite"}, None)
        active = Mock()
        active.get_id.return_value = "Unite"
        client = Mock()
        client.get_active_connections.return_value = [active]
        NM.Client.new = Mock(return_value=client)

        self.assertTrue(gateway.get_lte_state())
        NM.Client.new.assert_called_once_with(None)

    def test_get_lte_state_false_when_not_active(self):
        import gi.repository.NM as NM

        gateway = Gateway({CONF_CONNECTION_NAME: "Unite"}, None)
        active = Mock()
        active.get_id.return_value = "Other"
        client = Mock()
        client.get_active_connections.return_value = [active]
        NM.Client.new = Mock(return_value=client)

        self.assertFalse(gateway.get_lte_state())

    def test_nm_client_is_created_on_glib_thread(self):
        import gi.repository.NM as NM
        import mm_modem.gateway as gateway_module

        gateway = Gateway({}, None)
        gateway._glib_thread = threading.Thread()
        client = Mock()
        creation_thread = []
        create_client = Mock(
            side_effect=lambda *_args: (
                creation_thread.append(threading.get_ident()) or client
            )
        )

        def schedule_on_glib_thread(callback):
            worker = threading.Thread(target=callback)
            worker.start()
            worker.join()

        with (
            patch.object(NM.Client, "new", create_client),
            patch.object(gateway_module.GLib, "idle_add", schedule_on_glib_thread),
        ):
            self.assertIs(gateway._get_nm_client(), client)

        create_client.assert_called_once_with(None)
        self.assertNotEqual(creation_thread[0], threading.get_ident())

    def test_on_object_added_without_messaging_does_not_crash(self):
        import gi.repository.ModemManager as MM

        hass = Mock()
        hass.bus = Mock()
        hass.loop = None
        gateway = Gateway({}, hass)
        modem = Mock()
        modem.get_state.return_value = object()
        MM.ModemState.FAILED = object()
        obj = Mock()
        obj.get_modem.return_value = modem
        obj.get_modem_messaging.return_value = None

        gateway.on_object_added(Mock(), obj)

        self.assertIs(gateway._modem_object, obj)
        self.assertIsNone(gateway._messaging)
        hass.bus.fire.assert_called_once()

    def test_dial_voice_without_voice_interface_raises(self):
        from mm_modem.exceptions import GSMGatewayException

        gateway = Gateway({}, Mock())
        mm_obj = Mock()
        mm_obj.get_modem_voice.return_value = None
        gateway._modem_object = mm_obj

        with self.assertRaises(GSMGatewayException):
            gateway.dial_voice("12345")

    def test_lte_up_uses_service_connection_name_override(self):
        hass = Mock()
        hass.bus = Mock()
        hass.loop = None
        gateway = Gateway({CONF_CONNECTION_NAME: "cfg-conn"}, hass)

        conn = Mock()
        conn.get_id.return_value = "svc-conn"
        conn.get_path.return_value = "/nm/conn/1"
        client = Mock()
        client.get_connections.return_value = [conn]
        gateway._nm_client = client

        gateway.lte_up("svc-conn")

        client.activate_connection_async.assert_called_once()

    def test_lte_down_uses_service_connection_name_override(self):
        hass = Mock()
        hass.bus = Mock()
        hass.loop = None
        gateway = Gateway({CONF_CONNECTION_NAME: "cfg-conn"}, hass)

        active = Mock()
        active.get_id.return_value = "svc-conn"
        active.get_path.return_value = "/nm/active/1"
        client = Mock()
        client.get_active_connections.return_value = [active]
        gateway._nm_client = client

        gateway.lte_down("svc-conn")

        client.deactivate_connection_async.assert_called_once()


class NotifyServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_async_get_service_and_send_message(self):
        from homeassistant.const import CONF_RECIPIENT
        from mm_modem.notify import async_get_service

        gateway = Mock()
        hass = Mock(data={DOMAIN: {MODEM_GATEWAY: gateway}})
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
        service = await async_get_service(hass, {CONF_RECIPIENT: "+12345"})

        await service.send_message("hello")
        gateway.send_sms.assert_called_once_with("+12345", "hello")

        gateway.send_sms.reset_mock()
        await service.send_message("hi", target=["+999"])
        gateway.send_sms.assert_called_once_with("+999", "hi")


class SmsSensorFixesTest(unittest.IsolatedAsyncioTestCase):
    def test_options_override_yaml_sms_removal_setting(self):
        entry = SimpleNamespace(
            data={CONF_REMOVE_INCOMING_SMS: False},
            options={CONF_REMOVE_INCOMING_SMS: True},
        )
        self.assertTrue(GsmModemSmsSensor._read_remove_incoming_sms(entry))

    async def test_update_missing_gateway_is_safe(self):
        hass = Mock(data={DOMAIN: {}})
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
        bus = Mock()
        bus.async_listen = Mock(return_value=Mock())
        bus.async_fire = Mock()
        hass.bus = bus
        sensor = GsmModemSmsSensor(hass, Mock(data={}))

        await sensor.async_update()

        self.assertIsNone(sensor.native_value)

    async def test_update_none_messages_is_safe(self):
        mock_gateway = Mock()
        mock_gateway.get_sms_messages.return_value = None
        hass = Mock(data={DOMAIN: {MODEM_GATEWAY: mock_gateway}})
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
        bus = Mock()
        bus.async_listen = Mock(return_value=Mock())
        bus.async_fire = Mock()
        hass.bus = bus
        sensor = GsmModemSmsSensor(hass, Mock(data={}))

        await sensor.async_update()

        self.assertEqual(sensor._messages, [])
        self.assertIsNone(sensor.native_value)
        bus.async_fire.assert_not_called()

    async def test_remove_incoming_sms_deletes_new_message(self):
        mock_gateway = Mock()
        mock_gateway.get_sms_messages.return_value = [
            SmsMessage(path="/m/p/1", number="01234", text="msg", timestamp="t1"),
        ]
        mock_gateway.delete_sms_message = AsyncMock()
        hass = Mock(data={DOMAIN: {MODEM_GATEWAY: mock_gateway}})
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))
        bus = Mock()
        bus.async_listen = Mock(return_value=Mock())
        bus.async_fire = Mock()
        hass.bus = bus
        sensor = GsmModemSmsSensor(hass, Mock(data={CONF_REMOVE_INCOMING_SMS: True}))

        await sensor.async_update()

        bus.async_fire.assert_any_call(
            event_type="mm_modem_incoming_sms",
            event_data={
                "path": "/m/p/1",
                "number": "01234",
                "timestamp": "t1",
                "text": "msg",
            },
        )
        mock_gateway.delete_sms_message.assert_awaited_once_with("/m/p/1")


class BinarySensorFixesTest(unittest.TestCase):
    def test_gsm_modem_update_missing_gateway_sets_unavailable(self):
        hass = Mock(data={DOMAIN: {}})
        bus = Mock()
        bus.async_listen = Mock(return_value=Mock())
        hass.bus = bus
        sensor = GsmModemSensor(hass)

        sensor.update()

        self.assertFalse(sensor.is_on)
        self.assertEqual(sensor.extra_state_attributes["modem_status"], "none")
        self.assertEqual(sensor.extra_state_attributes["cell_operator"], "none")
        self.assertEqual(sensor.extra_state_attributes["signal_strength"], 0)

    def test_lte_update_missing_gateway_sets_unavailable(self):
        hass = Mock(data={DOMAIN: {}})
        bus = Mock()
        bus.async_listen = Mock(return_value=Mock())
        hass.bus = bus
        sensor = LteConnectionSensor(hass)

        sensor.update()

        self.assertFalse(sensor.is_on)
        self.assertFalse(sensor._lte_status)


class SmsForgetEventTest(unittest.IsolatedAsyncioTestCase):
    async def test_options_update_reloads_entry(self):
        from mm_modem import _async_update_listener

        hass = Mock()
        hass.config_entries.async_reload = AsyncMock()
        entry = Mock(entry_id="modem-entry")

        await _async_update_listener(hass, entry)

        hass.config_entries.async_reload.assert_awaited_once_with("modem-entry")

    async def test_legacy_yaml_is_imported(self):
        from homeassistant import config_entries
        from mm_modem import async_setup

        hass = Mock()
        hass.config_entries = Mock()
        hass.config_entries.flow.async_init = AsyncMock()
        config = {
            DOMAIN: {
                CONF_CONNECTION_NAME: "Unite",
                CONF_REMOVE_INCOMING_SMS: True,
            }
        }

        self.assertTrue(await async_setup(hass, config))

        hass.config_entries.flow.async_init.assert_awaited_once_with(
            DOMAIN,
            context={"source": config_entries.SOURCE_IMPORT},
            data=config[DOMAIN],
        )

    async def test_sms_forget_fires_correct_event(self):
        from mm_modem.__init__ import async_setup_entry

        hass = Mock()
        hass.data = {DOMAIN: {}}
        hass.bus = Mock()
        hass.bus.async_listen = Mock(return_value=Mock())
        hass.bus.async_listen_once = Mock(return_value=Mock())
        hass.bus.async_fire_internal = Mock()
        hass.services = Mock()
        hass.services.has_service = Mock(return_value=False)
        hass.services.async_register = Mock()
        hass.config_entries = Mock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.async_add_executor_job = AsyncMock(side_effect=lambda func, *a: func(*a))

        unload_callbacks = []
        entry = Mock()
        entry.async_on_unload = unload_callbacks.append
        entry.add_update_listener = Mock(return_value=lambda: None)

        gateway = Mock()
        gateway.async_added_to_hass = AsyncMock()

        with patch("mm_modem.gateway.create_modem_gateway", return_value=gateway):
            await async_setup_entry(hass, entry)

        calls = [c for c in hass.services.async_register.call_args_list if c.args[1] == "sms_forget"]
        self.assertTrue(calls, "sms_forget service should be registered")
        handler = calls[0].args[2]
        handler(Mock())
        hass.bus.async_fire_internal.assert_called_with(EVT_SMS_FORGET)
        self.assertEqual(EVT_SMS_FORGET, "mm_modem_sms_forget")

    async def test_unload_stops_gateway_after_platform_unload(self):
        from mm_modem import async_unload_entry

        gateway = Mock()
        hass = Mock()
        hass.data = {DOMAIN: {MODEM_GATEWAY: gateway}}
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)
        entry = Mock()

        self.assertTrue(await async_unload_entry(hass, entry))

        hass.config_entries.async_unload_platforms.assert_awaited_once_with(
            entry, ["binary_sensor", "sensor"]
        )
        gateway.stop_glib_loop.assert_called_once_with(None)
        self.assertNotIn(MODEM_GATEWAY, hass.data[DOMAIN])


if __name__ == "__main__":
    unittest.main()
