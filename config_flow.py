# Copyright (c) 2026 Vladimir Kozlov <vkozloff@gmail.com>
# SPDX-License-Identifier: MIT

"""Config flow for ModemManager integration."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv

from .const import CONF_CONNECTION_NAME, CONF_REMOVE_INCOMING_SMS, DOMAIN


def _config_schema(defaults=None):
    """Return the setup form schema with current values as defaults."""
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_CONNECTION_NAME,
                default=defaults.get(CONF_CONNECTION_NAME, ""),
            ): cv.string,
            vol.Required(
                CONF_REMOVE_INCOMING_SMS,
                default=defaults.get(CONF_REMOVE_INCOMING_SMS, False),
            ): cv.boolean,
        }
    )


class MMModemConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for mm_modem."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Set up the integration from the UI."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(title="ModemManager", data=user_input)

        return self.async_show_form(step_id="user", data_schema=_config_schema())

    async def async_step_import(self, user_input=None):
        """Import the legacy YAML configuration."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="ModemManager", data=user_input or {}
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow handler."""
        return MMModemOptionsFlow(config_entry)


class MMModemOptionsFlow(config_entries.OptionsFlow):
    """Handle mm_modem options."""

    def __init__(self, config_entry):
        """Store the config entry being edited."""
        self._config_entry = config_entry

    async def async_step_init(self, user_input=None):
        """Edit connection and incoming SMS settings."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        defaults = {**self._config_entry.data, **self._config_entry.options}
        return self.async_show_form(
            step_id="init", data_schema=_config_schema(defaults)
        )
