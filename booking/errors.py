"""Business errors raised by booking/services.py. Each one carries the HTTP status the API returns for it."""


class BookingError(Exception):
    status = 400

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class InvalidInput(BookingError):
    status = 400


class NotFound(BookingError):
    status = 404


class NotEnoughSeats(BookingError):
    status = 409


class UserSeatLimit(BookingError):
    status = 409


class Conflict(BookingError):
    status = 409


class Gone(BookingError):
    status = 410
