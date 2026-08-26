$ErrorActionPreference = "Stop"
& .\.venv\Scripts\python.exe -m streamlit run app.py --server.fileWatcherType none
