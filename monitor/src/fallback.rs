//! Platforms without a backend (neither macOS nor Windows). Reports nothing.

use crate::OsReadings;

pub struct Reader;

impl Reader {
    pub fn new() -> Self {
        Self
    }

    pub fn read(&mut self) -> OsReadings {
        OsReadings::default()
    }
}
