/// Error surface mirroring the platform envelope {"error": {code, message, details}}.
library;

class AetherError implements Exception {
  final int status;
  final String code;
  final String message;
  final dynamic details;

  AetherError(this.status, this.code, this.message, [this.details]);

  @override
  String toString() => 'AetherError($status, $code): $message';
}
