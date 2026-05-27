import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

def load_data(andro_path, master_excel_path, sheet_name):
    """
    載入並預處理 AndroMoney 與 信用卡總表資料
    """
    if not os.path.exists(andro_path):
        raise FileNotFoundError(f"找不到 AndroMoney CSV 檔案：{andro_path}")
    if not os.path.exists(master_excel_path):
        raise FileNotFoundError(f"找不到年度信用卡總表 Excel 檔案：{master_excel_path}")
        
    # 1. 讀取 AndroMoney CSV (以 Tab 字元 \t 分隔)
    df_andro = pd.read_csv(andro_path, sep='\t')
    df_andro['日期_dt'] = pd.to_datetime(df_andro['日期'].astype(str), format='%Y%m%d').dt.date
    df_andro['金額'] = df_andro['金額'].astype(int)
    
    # 2. 讀取 信用卡總表指定卡號 Sheet
    xls = pd.ExcelFile(master_excel_path)
    if sheet_name not in xls.sheet_names:
        raise ValueError(f"Excel 檔案中找不到頁籤：{sheet_name}。現有頁籤為：{xls.sheet_names}")
        
    df_cc = pd.read_excel(xls, sheet_name)
    
    # 排除無效列（如空的日期列、合計列、系統警示等）
    df_cc = df_cc[df_cc['消費日'].notna() & df_cc['繳款金額'].notna()]
    df_cc = df_cc[~df_cc['消費明細'].str.contains('【本期金額加總】|全帳單加總|全期金額加總|系統警告', na=True, case=False)]
    
    # 轉換日期 (對帳單中消費日格式為 YYYY/MM/DD)
    df_cc['消費日_dt'] = pd.to_datetime(df_cc['消費日'].astype(str), format='%Y/%m/%d').dt.date
    df_cc['繳款金額'] = df_cc['繳款金額'].astype(int)
    
    return df_andro, df_cc

def analyze_comparison(andro_path, master_excel_path, sheet_name):
    df_andro, df_cc = load_data(andro_path, master_excel_path, sheet_name)
    
    andro_total_rows = len(df_andro)
    cc_total_rows = len(df_cc)
    
    print("="*60)
    print(f"📊 數據概況：")
    print(f"  - AndroMoney 記帳總筆數: {andro_total_rows} 筆")
    print(f"  - 信用卡對帳單消費明細筆數: {cc_total_rows} 筆")
    print("="*60)
    
    # 初始化匹配標記
    df_andro['matched'] = False
    df_andro['match_type'] = ''
    df_andro['cc_index'] = -1
    
    df_cc['matched'] = False
    df_cc['match_type'] = ''
    df_cc['andro_index'] = -1
    
    # ----------------------------------------------------
    # 階段 1：精確比對（金額完全相同，且消費日期差距在 +- 3 天以內）
    # ----------------------------------------------------
    for i, row_a in df_andro.iterrows():
        amt = row_a['金額']
        dt = row_a['日期_dt']
        
        # 尋找金額相同、日期差距小於等於 3 天、且尚未被比對的信用卡紀錄
        mask = (~df_cc['matched']) & (df_cc['繳款金額'] == amt)
        if mask.any():
            candidates = df_cc[mask]
            diffs = (candidates['消費日_dt'] - dt).abs()
            nearest_idx = diffs.idxmin()
            if diffs[nearest_idx] <= timedelta(days=3):
                df_andro.at[i, 'matched'] = True
                df_andro.at[i, 'match_type'] = 'exact'
                df_andro.at[i, 'cc_index'] = nearest_idx
                
                df_cc.at[nearest_idx, 'matched'] = True
                df_cc.at[nearest_idx, 'match_type'] = 'exact'
                df_cc.at[nearest_idx, 'andro_index'] = i
                
    # ----------------------------------------------------
    # 階段 2：寬鬆比對（金額完全相同，但消費日期差距大於 3 天）
    # ----------------------------------------------------
    for i, row_a in df_andro.iterrows():
        if df_andro.at[i, 'matched']:
            continue
        amt = row_a['金額']
        dt = row_a['日期_dt']
        
        mask = (~df_cc['matched']) & (df_cc['繳款金額'] == amt)
        if mask.any():
            candidates = df_cc[mask]
            diffs = (candidates['消費日_dt'] - dt).abs()
            nearest_idx = diffs.idxmin()
            
            df_andro.at[i, 'matched'] = True
            df_andro.at[i, 'match_type'] = 'loose'
            df_andro.at[i, 'cc_index'] = nearest_idx
            
            df_cc.at[nearest_idx, 'matched'] = True
            df_cc.at[nearest_idx, 'match_type'] = 'loose'
            df_cc.at[nearest_idx, 'andro_index'] = i

    # ----------------------------------------------------
    # 輸出統計結果
    # ----------------------------------------------------
    exact_count = (df_andro['match_type'] == 'exact').sum()
    loose_count = (df_andro['match_type'] == 'loose').sum()
    unmatched_andro_cnt = (~df_andro['matched']).sum()
    unmatched_cc_cnt = (~df_cc['matched']).sum()
    
    print(f"🔍 比對統計結果：")
    print(f"  - 1. 完全匹配 (金額相同且日期差距 <= 3天): {exact_count} 筆")
    print(f"  - 2. 模糊匹配 (金額相同但日期不同): {loose_count} 筆")
    print(f"  - 3. AndroMoney 未匹配 (記了帳但卡片無直接金額): {unmatched_andro_cnt} 筆")
    print(f"  - 4. 信用卡對帳單 未匹配 (卡片消費但與帳面無直接對應): {unmatched_cc_cnt} 筆")
    print("="*60)
    
    # ----------------------------------------------------
    # 分析 1：信用卡未匹配紀錄 (退款、折抵、分期)
    # ----------------------------------------------------
    unmatched_cc = df_cc[~df_cc['matched']].copy()
    
    # A. 退款或紅利/點數折抵 (繳款金額為負數)
    refunds_cc = unmatched_cc[unmatched_cc['繳款金額'] < 0]
    print(f"\n💡 [信用卡對帳單特有] 退款、點數/紅利折抵明細 (共 {len(refunds_cc)} 筆)：")
    if not refunds_cc.empty:
        print(refunds_cc[['消費日', '消費明細', '繳款金額']].to_string(index=False))
    else:
        print("  無退款或折抵紀錄")
    
    # B. 剩下的正數金額未匹配
    unmatched_positive_cc = unmatched_cc[unmatched_cc['繳款金額'] > 0]
    
    # C. 檢查是否為分期付款明細 (如學雜費分期、綜合所得稅分期)
    installments_cc = unmatched_positive_cc[unmatched_positive_cc['消費明細'].str.contains('分\d+期|之第', na=True)]
    print(f"\n💡 [信用卡對帳單特有] 分期付款明細 (共 {len(installments_cc)} 筆)：")
    if not installments_cc.empty:
        print(installments_cc[['消費日', '消費明細', '繳款金額']].head(15).to_string(index=False))
        if len(installments_cc) > 15:
            print(f"  ... 以及其他 {len(installments_cc) - 15} 筆分期明細。")
    else:
        print("  無分期明細")
        
    # D. 其他正數未匹配（可能漏記帳、或超商繳費合併金額之項目）
    other_cc = unmatched_positive_cc[~unmatched_positive_cc['消費明細'].str.contains('分\d+期|之第', na=True)]
    print(f"\n💡 [信用卡對帳單特有] 其他消費 (共 {len(other_cc)} 筆，可能為超商合併代收或漏記項目)：")
    if not other_cc.empty:
        print(other_cc[['消費日', '消費明細', '繳款金額']].head(15).to_string(index=False))
        if len(other_cc) > 15:
            print(f"  ... 以及其他 {len(other_cc) - 15} 筆消費。")
    else:
        print("  無其他未匹配消費")
    print("="*60)

    # ----------------------------------------------------
    # 分析 2：AndroMoney 未匹配紀錄 (總額記帳、手續費拆分、未到期帳單)
    # ----------------------------------------------------
    unmatched_andro = df_andro[~df_andro['matched']].copy()
    print(f"\n💡 [AndroMoney特有] 記了帳但信用卡無直接對應金額的明細 (共 {len(unmatched_andro)} 筆)：")
    print("  (通常為：學雜費或所得稅以『總額』記錄、超商繳費分拆明細、手續費、或尚未出帳的5月中旬消費)")
    if not unmatched_andro.empty:
        print(unmatched_andro[['日期', '分類', '子分類', '金額', '備註']].head(20).to_string(index=False))
        if len(unmatched_andro) > 20:
            print(f"  ... 以及其他 {len(unmatched_andro) - 20} 筆記帳。")
    else:
        print("  無未匹配記帳紀錄")
    print("="*60)

if __name__ == "__main__":
    # 預設路徑與設定
    ANDRO_FILE = 'andromoney_esun_only.csv'
    MASTER_EXCEL = 'ESUN_CreditCard_Master.xlsx'
    CARD_SHEET = '4751-XXXX-XXXX-4481'
    
    print("🚀 開始執行 AndroMoney 與 信用卡總表比對分析...")
    try:
        analyze_comparison(ANDRO_FILE, MASTER_EXCEL, CARD_SHEET)
    except Exception as e:
        print(f"❌ 執行發生錯誤：{e}")
