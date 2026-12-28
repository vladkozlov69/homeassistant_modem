# Copyright (c) 2026 Vladimir Kozlov <vkozloff@gmail.com>
# SPDX-License-Identifier: MIT

"""The sms component."""

import logging

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_CONNECTION_NAME,
    ATTR_MESSAGE,
    ATTR_PHONE_NUMBER,
    ATTR_SMS_PATH,
    DOMAIN,
    EVT_SMS_FORGET,
    MODEM_GATEWAY,
)
from .dialer import get_dialer_service
from .gateway import create_modem_gateway, get_modem_gateway
from .lte import get_lte_service
from .notify import get_sms_service

MM_SEND_SMS_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PHONE_NUMBER): cv.string,
        vol.Required(ATTR_MESSAGE): cv.string,
    }
)

MM_DELETE_SMS_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SMS_PATH): cv.string,
    }
)

MM_DIAL_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PHONE_NUMBER): cv.string,
    }
)

MM_LTE_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONNECTION_NAME): cv.string,
    }
)

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass, config):
    """Import the legacy YAML configuration as a config entry."""
    conf = config.get(DOMAIN)
    if conf is None:
        _LOGGER.debug("No config for %s, skipping setup.", DOMAIN)
        return True

    _LOGGER.warning(
        "YAML setup for %s is deprecated; configure it from Settings > Devices & services.",
        DOMAIN,
    )
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_IMPORT},
        data=dict(conf),
    )
    return True


async def async_setup_entry(hass, entry):
    """Set up the LTE Modem integration from a config entry."""

    async def handle_send_sms(call):
        """Handle the sms sending service call."""
        number = call.data.get(ATTR_PHONE_NUMBER)
        message = call.data.get(ATTR_MESSAGE)
        gateway = get_modem_gateway(hass)
        await hass.async_add_executor_job(gateway.send_sms, number, message)

    async def handle_delete_sms(call):
        """Handle the sms deleting service call."""
        path = call.data.get(ATTR_SMS_PATH)
        sms_service = get_sms_service(hass)
        await sms_service.delete_message(path)

    async def handle_dial(call):
        """Handle the voice dial service call."""
        number = call.data.get(ATTR_PHONE_NUMBER)
        dialer_service = get_dialer_service(hass)
        await dialer_service.dial(number)

    async def handle_lte_up(call):
        """Handle the LTE up service call."""
        lte_service = get_lte_service(hass)
        await lte_service.lte_up(call.data.get(ATTR_CONNECTION_NAME))

    async def handle_lte_down(call):
        """Handle the LTE down service call."""
        lte_service = get_lte_service(hass)
        await lte_service.lte_down(call.data.get(ATTR_CONNECTION_NAME))

    @callback
    def handle_sms_forget(call):
        """Handle the sms forgetting service call."""
        _LOGGER.debug("Firing event: %s", EVT_SMS_FORGET)
        hass.bus.async_fire_internal(EVT_SMS_FORGET)

    domain_data = hass.data.setdefault(DOMAIN, {})
    if not isinstance(domain_data, dict):
        domain_data = {}
        hass.data[DOMAIN] = domain_data

    modem_gateway = create_modem_gateway(entry, hass)
    if not modem_gateway:
        return False

    domain_data[MODEM_GATEWAY] = modem_gateway
    try:
        await modem_gateway.async_added_to_hass()
        await hass.config_entries.async_forward_entry_setups(
            entry, ["binary_sensor", "sensor"]
        )
    except Exception:
        modem_gateway.stop_glib_loop(None)
        domain_data.pop(MODEM_GATEWAY, None)
        raise

    hass.services.async_register(
        DOMAIN, "send_sms", handle_send_sms, schema=MM_SEND_SMS_SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "delete_sms", handle_delete_sms, schema=MM_DELETE_SMS_SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "dial", handle_dial, schema=MM_DIAL_SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "lte_up", handle_lte_up, schema=MM_LTE_SERVICE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "lte_down", handle_lte_down, schema=MM_LTE_SERVICE_SCHEMA
    )
    hass.services.async_register(DOMAIN, "sms_forget", handle_sms_forget)

    entry.async_on_unload(
        hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, modem_gateway.stop_glib_loop
        )
    )
    entry.async_on_unload(lambda: _remove_services(hass))
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass, entry):
    """Unload the integration and release gateway resources."""
    if not await hass.config_entries.async_unload_platforms(
        entry, ["binary_sensor", "sensor"]
    ):
        return False

    domain_data = hass.data.get(DOMAIN, {})
    gateway = domain_data.pop(MODEM_GATEWAY, None)
    if gateway is not None:
        gateway.stop_glib_loop(None)
    return True


async def _async_update_listener(hass, entry):
    """Reload after options change."""
    await hass.config_entries.async_reload(entry.entry_id)


@callback
def _remove_services(hass):
    """Remove services registered by this integration."""
    for service in (
        "send_sms",
        "delete_sms",
        "dial",
        "lte_up",
        "lte_down",
        "sms_forget",
    ):
        hass.services.async_remove(DOMAIN, service)
