/**
 * Official JavaScript and TypeScript client for Rhover Connect.
 *
 * - `Rhover`: an app's own calls with its secret key (`rho_live_sk_`
 *   production, `rho_test_sk_` sandbox). Server-side only.
 * - `Rhover.forPerson` (`RhoverForPerson`): a partner app acting for one
 *   person, with the access token the person granted through Rhover sign-in,
 *   renewed through your `refresh` function. Server-side only.
 * - `RhoverOAuth`: sign the person in (discovery, PKCE, code exchange, refresh).
 * - `webhooks.verify`: check a webhook delivery, with replay protection
 *   (provisional scheme).
 */

export {
  type AccessTokenSource,
  Rhover,
  RhoverForPerson,
  type RhoverForPersonOptions,
  type RhoverOptions,
} from "./client.js";
export { LIVE_ORIGIN, type Mode, newOperationId } from "./config.js";
export {
  APIError,
  type APIErrorInit,
  ApprovalMismatchError,
  AuthenticationRequiredError,
  ConfigurationError,
  DeniedError,
  ERRORS_BY_CODE,
  ExpiredError,
  type FailureDetail,
  GrantRequiredError,
  HumanActionRequiredError,
  InvalidInputError,
  LawyerUnavailableError,
  type Next,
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
} from "./errors.js";
export type * from "./generated/operations.js";
export { APP_OPERATIONS, CONTRACT_VERSION, FAILURE_CODES, PERSON_OPERATIONS } from "./generated/operations.js";
export {
  type AuthorizationRequest,
  OAuthError,
  RhoverOAuth,
  type RhoverOAuthOptions,
  type TokenSet,
} from "./oauth.js";
export type { ClientOptions, RequestOptions } from "./options.js";
export { VERSION } from "./version.js";
export * as webhooks from "./webhooks/index.js";
