# INDD preview converter

Upstream: https://github.com/storytold/indd-utils/tree/368a72e486749bf9689857d6fdc85292ebe017aa

The original source archive and license texts are included. The replacement `story.rs` and readable `stable-rust.patch` retain the original control flow using stable Rust syntax. No other source is changed. The converter is compiled offline with no Cargo dependencies and runs as a separate, bounded process. It converts INDD document structure to IDML; Scribus supplies the PDF compatibility preview. External linked media is removed before layout rendering. This is not an Adobe renderer and does not promise identical typography or complete effects support.
