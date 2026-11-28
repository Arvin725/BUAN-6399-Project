#!/usr/bin/env python3
import sys,sqlite3
from pathlib import Path
from datetime import date
import streamlit as st
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'code'))
from ui_pages import PAGES, MAIN_PAGES, ADVANCED_PAGES
from ui_pages import style, go, tr, render_page
from ui_components import brand_html
from jobs import DEFAULT_DB, AppError
from ui_pages import _r5_snapshot_picker
from workspace import Workspace
from semantic_app_run import local_reviewer


def main():
    st.set_page_config(page_title='BankAI | Research Intelligence',layout='wide',initial_sidebar_state='collapsed')
    # Local operator mode only. Do not expose unauthenticated paid/review routes
    # by changing the server bind address. A reverse proxy/tunnel is not supported.
    if st.get_option('server.address') not in ('127.0.0.1','::1'):
        st.error('BankAI requires a loopback server address for local operator mode. / BankAI 僅支援本機操作，請使用 127.0.0.1。');return
    load_dotenv(ROOT/'.env',override=False)
    st.session_state['m4_active']=True
    page=st.session_state.get('m4_nav','results')
    if page=='overview':
        page='results'
        st.session_state['m4_nav']=page
    operator=bool(local_reviewer())
    if page not in PAGES or (page in ADVANCED_PAGES and not operator):
        page='results'
        st.session_state['m4_nav']=page
    style(st)
    from bankai_prism import shell_style, render_nav
    shell_style(st)
    lang=render_nav(st,page,operator,go,PAGES,MAIN_PAGES,ADVANCED_PAGES,_r5_snapshot_picker,Workspace(ROOT))
    t=lambda z,e:tr(lang,z,e)
    # The current selection is a versioned R1–R4 revision, not the old SQLite.
    cutoff=st.session_state.get('m4_cutoff_saved',date.today()).isoformat()
    try:
        render_page(st,lang,DEFAULT_DB,ROOT,cutoff,page)
    except (ValueError,OSError,sqlite3.Error,AppError,RuntimeError,ImportError,KeyError) as exc:st.error(t('無法完成目前操作：','Unable to complete this operation: ')+str(exc))

if __name__=='__main__':main()
