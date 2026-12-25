"""單獨開啟資料更新頁：streamlit run upload.py（需要管理密碼）"""
import streamlit as st

from clinic_app import admin

st.set_page_config(page_title="更新診所資料", page_icon="🔒")
admin()
