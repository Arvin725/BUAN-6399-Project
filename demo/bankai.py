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


def main():
    st.set_page_config(page_title='BankAI | Research Intelligence',layout='wide',initial_sidebar_state='expanded')
    # Local operator mode only. Do not expose unauthenticated paid/review routes
    # by changing the server bind address. A reverse proxy/tunnel is not supported.
    if st.get_option('server.address') not in ('127.0.0.1','::1'):
        st.error('BankAI requires a loopback server address for local operator mode. / BankAI 僅支援本機操作，請使用 127.0.0.1。');return
    load_dotenv(ROOT/'.env',override=False)
    st.session_state['m4_active']=True
    page=st.session_state.get('m4_nav','overview')
    if page not in PAGES:page='overview';st.session_state['m4_nav']=page
    style(st)
    with st.sidebar:
        current_lang=st.session_state.get('m4_language_v4',st.session_state.get('m4_language','en'))
        st.markdown(brand_html(tr(current_lang,'銀行 AI 研究情報平台','Banking research intelligence')),unsafe_allow_html=True)
        lang=st.segmented_control('Language / 語言',['en','zh'],default=current_lang,required=True,format_func=lambda k:'EN' if k=='en' else '繁中',key='m4_language_v4',width='stretch',label_visibility='collapsed')
        t=lambda z,e:tr(lang,z,e)
        st.divider()
        st.caption(t('主要功能','WORKSPACE'))
        icons={'overview':':material/dashboard:','analyze':':material/upload_file:','results':':material/analytics:','library':':material/folder_open:','review':':material/fact_check:','diagnostics':':material/settings:'}
        for k in MAIN_PAGES:
            kwargs={'m4_result_mode':'initiatives','m4_result_job':None} if k=='results' else {}
            st.button(PAGES[k][lang=='en'],key='nav_'+k,icon=icons[k],type='primary' if page==k else 'secondary',width='stretch',on_click=go,args=(st,k),kwargs=kwargs)
        st.divider()
        with st.expander(t('進階工具','Advanced tools'),expanded=page in ADVANCED_PAGES):
            for k in ADVANCED_PAGES:
                st.button(PAGES[k][lang=='en'],key='nav_'+k,icon=icons[k],type='primary' if page==k else 'secondary',width='stretch',on_click=go,args=(st,k))
            _r5_snapshot_picker(st,lang,Workspace(ROOT))
        st.caption(t('本機研究工作區','Local research workspace'))
    # The current selection is a versioned R1–R4 revision, not the old SQLite.
    cutoff=st.session_state.get('m4_cutoff_saved',date.today()).isoformat()
    try:
        render_page(st,lang,DEFAULT_DB,ROOT,cutoff,page)
    except (ValueError,OSError,sqlite3.Error,AppError,RuntimeError,ImportError,KeyError) as exc:st.error(t('無法完成目前操作：','Unable to complete this operation: ')+str(exc))

if __name__=='__main__':main()
