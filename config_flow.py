"""Adds config flow for the Kidde integration."""

from collections.abc import Mapping
import logging
from types import MappingProxyType
from typing import Any

import probatio

from homeassistant import config_entries
from homeassistant.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import KiddeAPI, KiddeAPIAuthError, KiddeAPIData
from .const import (
    CONF_COOKIES,
    CONF_DEVICES,
    CONF_LOCATIONS,
    CONF_SAVE_RESPONSES,
    CONF_TIMEOUT,
    DATA_API,
    DEFAULT_SAVE_RESPONSES,
    DOMAIN,
    ScanInterval,
    Timeout,
)

_LOGGER = logging.getLogger(__name__)


class KiddeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Kidde integration."""

    VERSION = 1
    MINOR_VERSION = 0

    def __init__(self) -> None:
        """Initialize."""
        self.api: KiddeAPI = KiddeAPI()
        self.index: int = 0
        self.response: KiddeAPIData = KiddeAPIData()
        self.user_input: dict[str, Any] = {}

    @property
    def config_title(self) -> str:
        """Config title."""
        return self.user_input[CONF_EMAIL]

    async def async_step_user(self, user_input=None):
        """Async step user."""
        errors = {}

        if user_input is not None:
            self.user_input[CONF_EMAIL] = user_input[CONF_EMAIL]
            self.user_input[CONF_PASSWORD] = user_input[CONF_PASSWORD]
            self.api = KiddeAPI()

            try:
                await self.api.login(
                    email=self.user_input[CONF_EMAIL],
                    password=self.user_input[CONF_PASSWORD],
                )
            except KiddeAPIAuthError:
                errors["base"] = "invalid_auth"
            except Exception as exception:
                _LOGGER.exception("%s", type(exception).__name__)
                errors["base"] = "unknown"
            else:
                _LOGGER.debug("Login successful")
                return await self.async_finish_login(errors)

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_EMAIL): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.EMAIL,
                        )
                    ),
                    probatio.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.PASSWORD,
                        )
                    ),
                }
            ),
            errors=errors,
            last_step=False,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle reauthentication when the login is no longer valid."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for the password again and update the config entry."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        email = reauth_entry.data[CONF_EMAIL]

        if user_input is not None:
            api = KiddeAPI()
            try:
                await api.login(email=email, password=user_input[CONF_PASSWORD])
            except KiddeAPIAuthError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error during reauthentication")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(str(api.user_id))
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_COOKIES: api.cookies,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            description_placeholders={"email": email},
            errors=errors,
        )

    async def async_finish_login(self, errors):
        """Async finish login."""
        await self.async_set_unique_id(str(self.api.user_id))
        self._abort_if_unique_id_configured()

        self.user_input[CONF_COOKIES] = self.api.cookies
        try:
            self.response = await self.api.update()
        except KiddeAPIAuthError:
            errors["base"] = "update_failed"

        return await self.async_step_locations()

    async def async_step_locations(self, user_input=None):
        """Async step locations."""
        errors = {}

        if user_input is not None:
            self.user_input[CONF_LOCATIONS] = []

            for location in self.response.locations:
                if location.label_long in user_input[CONF_LOCATIONS]:
                    self.user_input[CONF_LOCATIONS].append(location.id)

            return await self.async_step_devices()

        location_names = [
            location.label_long
            for location in self.response.locations
            if location.label_long
        ]

        if not location_names:
            return await self.async_step_devices()

        return self.async_show_form(
            step_id="locations",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_LOCATIONS, default=location_names
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=location_names,
                            multiple=True,
                            mode=SelectSelectorMode.DROPDOWN,
                            sort=True,
                        )
                    ),
                }
            ),
            errors=errors,
            last_step=False,
        )

    async def async_step_devices(self, user_input=None):
        """Async step devices."""
        errors = {}

        if user_input is not None:
            if not self.user_input.get(CONF_DEVICES):
                self.user_input[CONF_DEVICES] = []

            for location in self.response.locations:
                if location.id == self.user_input[CONF_LOCATIONS][self.index]:
                    for device in location.devices:
                        if device.label in user_input[CONF_DEVICES]:
                            self.user_input[CONF_DEVICES].append(device.id)
                    self.index += 1

        if self.index == len(self.user_input[CONF_LOCATIONS]):
            self.index = 0
            return await self.async_step_advanced()

        for location in self.response.locations:
            if location.id == self.user_input[CONF_LOCATIONS][self.index]:
                device_names = [
                    device.label for device in location.devices if device.label
                ]

                if not device_names:
                    self.index += 1
                    return await self.async_step_devices()

                return self.async_show_form(
                    step_id="devices",
                    data_schema=probatio.Schema(
                        {
                            probatio.Optional(
                                CONF_DEVICES, default=device_names
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=device_names,
                                    multiple=True,
                                    mode=SelectSelectorMode.DROPDOWN,
                                    sort=True,
                                )
                            ),
                        }
                    ),
                    description_placeholders={
                        "location_name": location.label_long or ""
                    },
                    errors=errors,
                    last_step=False,
                )
        return None

    async def async_step_advanced(self, user_input=None):
        """Handle a flow initialized by the user."""
        if user_input is not None:
            self.user_input[CONF_SAVE_RESPONSES] = user_input[CONF_SAVE_RESPONSES]
            self.user_input[CONF_SCAN_INTERVAL] = user_input[CONF_SCAN_INTERVAL]
            self.user_input[CONF_TIMEOUT] = user_input[CONF_TIMEOUT]
            return self.async_create_entry(
                title=self.config_title, data=self.user_input
            )

        return self.async_show_form(
            step_id="advanced",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_SAVE_RESPONSES, default=DEFAULT_SAVE_RESPONSES
                    ): BooleanSelector(),
                    probatio.Optional(
                        CONF_SCAN_INTERVAL, default=ScanInterval.DEFAULT
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=ScanInterval.MIN,
                            max=ScanInterval.MAX,
                            step=ScanInterval.STEP,
                            unit_of_measurement=UnitOfTime.SECONDS,
                        )
                    ),
                    probatio.Optional(
                        CONF_TIMEOUT, default=Timeout.DEFAULT
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=Timeout.MIN,
                            max=Timeout.MAX,
                            step=Timeout.STEP,
                            unit_of_measurement=UnitOfTime.SECONDS,
                        )
                    ),
                }
            ),
            last_step=True,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Kidde options callback."""
        return KiddeOptionsFlowHandler()


class KiddeOptionsFlowHandler(config_entries.OptionsFlow):
    """Config flow options for Kidde."""

    def __init__(self) -> None:
        """Initialize Kidde options flow."""
        self.api = KiddeAPI()
        self.index: int = 0
        self.response: KiddeAPIData = KiddeAPIData()
        self.user_input: dict[str, Any] = {}

    @property
    def data(self) -> MappingProxyType[str, Any]:
        """Return the data from a config entry."""
        return self.config_entry.data

    @property
    def options(self) -> MappingProxyType[str, Any]:
        """Return the options from a config entry."""
        return self.config_entry.options

    async def async_step_init(self, errors):
        """Manage the options."""
        config_entry = self.hass.data[DOMAIN][self.config_entry.entry_id]
        self.api = config_entry[DATA_API]
        try:
            self.response = await self.api.update(
                target_locations=config_entry[CONF_LOCATIONS]
            )
        except KiddeAPIAuthError:
            errors["base"] = "update_failed"
        return await self.async_step_locations()

    async def async_step_locations(self, user_input=None):
        """Handle a flow initialized by the user."""
        if user_input is not None:
            self.user_input[CONF_LOCATIONS] = [
                location.id
                for location in self.response.locations
                if location.label_long in user_input[CONF_LOCATIONS]
            ]
            return await self.async_step_devices()

        conf_locations = [
            location.label_long
            for location in self.response.locations
            if location.id
            in self.options.get(CONF_LOCATIONS, self.data[CONF_LOCATIONS])
        ]
        location_names = [
            location.label_long
            for location in self.response.locations
            if location.label_long
        ]

        return self.async_show_form(
            step_id="locations",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_LOCATIONS, default=conf_locations
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=location_names,
                            multiple=True,
                            mode=SelectSelectorMode.DROPDOWN,
                            sort=True,
                        )
                    ),
                }
            ),
            last_step=False,
        )

    async def async_step_devices(self, user_input=None):
        """Handle a flow initialized by the user."""
        if user_input is not None:
            for location in self.response.locations:
                if location.id == self.user_input[CONF_LOCATIONS][self.index]:
                    self.user_input[CONF_DEVICES].extend(
                        [
                            device.id
                            for device in location.devices
                            if device.label in user_input[CONF_DEVICES]
                        ]
                    )
                    self.index += 1

        if self.index == len(self.user_input[CONF_LOCATIONS]):
            self.index = 0
            return await self.async_step_advanced()

        if self.index == 0:
            self.user_input[CONF_DEVICES] = []

        for location in self.response.locations:
            if location.id == self.user_input[CONF_LOCATIONS][self.index]:
                conf_devices = [
                    device.label
                    for device in location.devices
                    if device.id
                    in self.options.get(CONF_DEVICES, self.data[CONF_DEVICES])
                ]
                device_names = [
                    device.label for device in location.devices if device.label
                ]

                return self.async_show_form(
                    step_id="devices",
                    data_schema=probatio.Schema(
                        {
                            probatio.Optional(
                                CONF_DEVICES, default=conf_devices
                            ): SelectSelector(
                                SelectSelectorConfig(
                                    options=device_names,
                                    multiple=True,
                                    mode=SelectSelectorMode.DROPDOWN,
                                    sort=True,
                                )
                            ),
                        }
                    ),
                    description_placeholders={
                        "location_name": location.label_long or ""
                    },
                    last_step=False,
                )
        return None

    async def async_step_advanced(self, user_input=None):
        """Handle a flow initialized by the user."""
        if user_input is not None:
            self.user_input[CONF_SAVE_RESPONSES] = user_input[CONF_SAVE_RESPONSES]
            self.user_input[CONF_SCAN_INTERVAL] = user_input[CONF_SCAN_INTERVAL]
            self.user_input[CONF_TIMEOUT] = user_input[CONF_TIMEOUT]
            return self.async_create_entry(title="", data=self.user_input)

        conf_save_responses = self.options.get(
            CONF_SAVE_RESPONSES,
            self.data.get(CONF_SAVE_RESPONSES, DEFAULT_SAVE_RESPONSES),
        )
        conf_scan_interval = self.options.get(
            CONF_SCAN_INTERVAL, self.data.get(CONF_SCAN_INTERVAL, ScanInterval.DEFAULT)
        )
        conf_timeout = self.options.get(
            CONF_TIMEOUT, self.data.get(CONF_TIMEOUT, Timeout.DEFAULT)
        )

        return self.async_show_form(
            step_id="advanced",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_SAVE_RESPONSES, default=conf_save_responses
                    ): BooleanSelector(),
                    probatio.Optional(
                        CONF_SCAN_INTERVAL, default=conf_scan_interval
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=ScanInterval.MIN,
                            max=ScanInterval.MAX,
                            step=ScanInterval.STEP,
                            unit_of_measurement=UnitOfTime.SECONDS,
                        )
                    ),
                    probatio.Optional(
                        CONF_TIMEOUT, default=conf_timeout
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=Timeout.MIN,
                            max=Timeout.MAX,
                            step=Timeout.STEP,
                            unit_of_measurement=UnitOfTime.SECONDS,
                        )
                    ),
                }
            ),
            last_step=True,
        )
