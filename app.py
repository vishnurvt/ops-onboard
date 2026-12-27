"""Ops Onboard application entry point."""
from ops_onboard.guided_ui import main

# Keep Streamlit's executable entry point small. Rendering and session-state
# ownership live together in guided_ui; domain behavior is delegated to Platform.
main()
