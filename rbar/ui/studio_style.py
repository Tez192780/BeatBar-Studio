"""Studio palette and spacing. The original application stylesheet remains intact underneath."""
STUDIO_QSS = '''
QMainWindow { background:#12161c; }
QMainWindow::separator, QSplitter::handle { background:#10151c; width:5px; height:5px; }
QMainWindow::separator:hover, QSplitter::handle:hover { background:#478e91; }
QDockWidget, QDockWidget QWidget { background-color:#1b212a; }
QDockWidget::title { background:#1b212a; color:#adbbcc; padding:5px 10px; }
QDockWidget QWidget, QToolBar, QMenuBar, QMenu, #timelineHead, #previewHead { font-size:13px; }
QMenuBar { background:#161b22; padding:3px; }
QMenuBar::item { padding:4px 11px; }
QMenu::item:selected, QMenuBar::item:selected { background:#284447; }
QMenu::item { padding:6px 24px; }
QToolBar#studioTools { background:#1f2630; border-bottom:1px solid #303a47; padding:7px 10px; spacing:5px; }
QToolBar::separator { background:#394452; margin:5px 7px; width:1px; }
QPushButton, QDockWidget QPushButton { background:#242d39; border:1px solid #364353;
    padding:4px 8px; border-radius:5px; }
QPushButton:hover, QDockWidget QPushButton:hover { background:#2c3947; border-color:#526477; }
QPushButton:checked, QDockWidget QPushButton:checked { background:#233d41; color:#78ded8; border-color:#346360; }
QPushButton:disabled { color:#758395; }
QToolBar QPushButton { font-size:13px; min-height:21px; padding:4px 12px; }
QPushButton#exportPrimary { background:#68d5ce; color:#102a2a; border-color:#68d5ce; font-weight:bold; }
QPushButton#exportPrimary:hover { background:#89e6dd; }
QPushButton::menu-indicator { width:0; }
QDockWidget QComboBox QAbstractItemView { selection-background-color:#346360; }
QWidget#timelineHead { background:#192029; }
QWidget#previewHead { background:#101419; }
#timelineHead QLabel, #previewHead QLabel { font-size:13px; color:#bdc9d6; padding-right:4px; }
#timelineHead QLabel#clock { color:#68d5ce; font-weight:bold; }
#timelineHead QPushButton, #previewHead QPushButton { padding:3px 8px; }
QDockWidget QTabWidget::pane { border:0; }
QDockWidget #studioNav QPushButton { background:#1e252e; color:#99a9bc; border:0; border-bottom:3px solid #1e252e;
    min-height:30px; border-radius:0; padding:3px; }
QDockWidget #studioNav QPushButton:hover { color:#eef4fc; }
QDockWidget #studioNav QPushButton:checked { color:#68d5ce; border-bottom-color:#68d5ce; font-weight:bold; }
QDockWidget QGroupBox { margin-top:15px; border:1px solid #303a47; border-radius:5px; }
QDockWidget QGroupBox::title { color:#b8c8d8; background:#1b212a; left:7px; }
QDockWidget #appearance QGroupBox { margin:0; border:0; padding:3px; }
QDockWidget #appearance SummaryButton { padding:7px; }
QDockWidget #appearance QPushButton#section { padding-left:10px; }
QDockWidget #appearance QGroupBox::title { color:transparent; background:transparent; }
QDockWidget QPushButton#section { background:#1b212a; text-align:left; border:0; border-top:1px solid #313c49;
    border-radius:0; padding:3px 7px; font-weight:600; }
QDockWidget QPushButton#section:hover { background:#222c38; color:#8be6de; }
QDockWidget QLabel#summary { background:transparent; color:#9bafc1; font-weight:400; font-size:12px; }
QDockWidget QLineEdit, QDockWidget QComboBox, QDockWidget QSpinBox, QDockWidget QDoubleSpinBox,
#timelineHead QComboBox { background:#141a22; border:1px solid #334051; padding:3px 4px; border-radius:4px; }
QDockWidget QAbstractSpinBox QLineEdit { border:none; padding:0; }
QDockWidget QListWidget, QDockWidget QTableWidget { background:#151b23; border:1px solid #2f3945; border-radius:4px; }
QDockWidget QListWidget::item { padding:5px 3px; }
QDockWidget QListWidget::item:selected { background:#233d41; color:#c3fbf6; }
#typesDock QListWidget::item { padding:9px 6px; }
QSlider::sub-page:horizontal { background:#4eb3b2; border-radius:2px; }
QSlider::handle:horizontal { background:#68d5ce; width:12px; margin:-4px 0; border-radius:6px; }
QStatusBar { background:#192029; color:#a2b4c8; }
'''
