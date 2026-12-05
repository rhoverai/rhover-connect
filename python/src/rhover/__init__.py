"""Official Python client for Rhover Connect.

- ``Rhover`` / ``AsyncRhover``: an app's own calls with its secret key
  (``rho_live_sk_`` production, ``rho_test_sk_`` sandbox).
- ``Rhover.for_person`` (``RhoverForPerson`` / ``AsyncRhoverForPerson``): a
  partner app acting for one person, with the access token the person granted
  through Rhover sign-in, renewed through your ``refresh`` function.
- ``RhoverOAuth`` / ``AsyncRhoverOAuth``: sign the person in (discovery, PKCE,
  code exchange, refresh).
- ``rhover.webhooks.verify`` / ``rhover.webhooks.averify``: check a webhook
  delivery, with replay protection (provisional scheme).
- ``rhover.types``: the input and output ``TypedDict`` of every operation.
"""

from . import types, webhooks
from ._client import AsyncRhover, AsyncRhoverForPerson, Rhover, RhoverForPerson
from ._config import LIVE_ORIGIN, new_operation_id
from ._errors import (
    APIError,
    ApprovalMismatchError,
    AuthenticationRequiredError,
    ConfigurationError,
    DeniedError,
    ExpiredError,
    GrantRequiredError,
    HumanActionRequiredError,
    InvalidInputError,
    LawyerUnavailableError,
    OperationConflictError,
    RateLimitedError,
    RhoverConnectionError,
    RhoverError,
    RhoverTimeoutError,
    StaleVersionError,
    UnavailableError,
    UncertainError,
    UnexpectedResponseError,
    UnsupportedRepresentativeActionError,
)
from ._generated.operations import CONTRACT_VERSION
from ._oauth import AsyncRhoverOAuth, AuthorizationRequest, OAuthError, RhoverOAuth, TokenSet
from ._version import VERSION

__version__ = VERSION

__all__ = [
    "APIError",
    "ApprovalMismatchError",
    "AsyncRhover",
    "AsyncRhoverForPerson",
    "AsyncRhoverOAuth",
    "AuthorizationRequest",
    "AuthenticationRequiredError",
    "CONTRACT_VERSION",
    "ConfigurationError",
    "DeniedError",
    "ExpiredError",
    "GrantRequiredError",
    "HumanActionRequiredError",
    "InvalidInputError",
    "LIVE_ORIGIN",
    "LawyerUnavailableError",
    "OAuthError",
    "OperationConflictError",
    "RateLimitedError",
    "Rhover",
    "RhoverConnectionError",
    "RhoverError",
    "RhoverForPerson",
    "RhoverOAuth",
    "RhoverTimeoutError",
    "StaleVersionError",
    "TokenSet",
    "UnavailableError",
    "UncertainError",
    "UnexpectedResponseError",
    "UnsupportedRepresentativeActionError",
    "__version__",
    "new_operation_id",
    "types",
    "webhooks",
]
