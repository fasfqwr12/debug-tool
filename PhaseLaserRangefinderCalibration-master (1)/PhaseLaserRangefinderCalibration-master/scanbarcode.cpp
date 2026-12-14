#include "scanbarcode.h"
#include "ui_scanbarcode.h"
#include "QCloseEvent"
#include <QDebug>
#include <QTableWidget>

ScanBarcode::ScanBarcode(QWidget *parent) :
    QWidget(parent),
    ui(new Ui::ScanBarcode)
{
    ui->setupUi(this);

    QWidget::setWindowTitle("编码输入");

    QList<QString> NameList = {"机器编码"};
    QList<QString> MachineNumber = {"1号机","2号机","3号机"};

    ui->tableWidget->setColumnCount(NameList.size());
    ui->tableWidget->setRowCount(3);
    ui->tableWidget->setHorizontalHeaderLabels(NameList);
    ui->tableWidget->setVerticalHeaderLabels(MachineNumber);
    ui->tableWidget->setColumnWidth(0, 250);
    QWidget::setFixedSize(320,290);

    ui->tableWidget->setSelectionBehavior ( QAbstractItemView::SelectRows);
    ui->tableWidget->setSelectionMode ( QAbstractItemView::SingleSelection);
    ui->tableWidget->setCurrentCell(0, 0);
}

ScanBarcode::~ScanBarcode()
{
    delete ui;
}

void ScanBarcode::closeEvent(QCloseEvent*event){
    InterfaceState = true;

    for (int i = 0; i < 3; i++) {
        ui->tableWidget->setItem(i, 0, NULL);
    }
}

void ScanBarcode::keyPressEvent(QKeyEvent *event)
{
    if(event->key() == 16777219){
        DeleteRow();
        return;
    }
}


void ScanBarcode::DeleteRow(){
    QList<int> rows = {};
    for (int i = 0; i < 3; i++) {
        QTableWidgetItem *item = ui->tableWidget->item(i , 0);
        if(item != NULL){
            rows << i;
        }
    }
    if(rows.size() != 0){
        ui->tableWidget->setItem(rows.back(), 0, NULL);
    }
}


void ScanBarcode::on_pushButton_clicked()
{
    ui->tableWidget->setCurrentCell(0, 0);

    QList<QString> MachineCode;
    for (int i = 0; i < 3; i++) {
        QString data;
        QTableWidgetItem *item = ui->tableWidget->item(i , 0);
        if(item != NULL){
            data = item->text();
        }
        else{
            data = "无编号";
        }
        MachineCode << data;
    }
    emit sigMachineCode(MachineCode);

    InterfaceResult = true;

    QWidget::close();
}

void ScanBarcode::on_pushButton_2_clicked()
{
    InterfaceResult = false;

    QWidget::close();
}

void ScanBarcode::on_tableWidget_cellChanged(int row, int column)
{
    bool state = true;
    for (int i = 0; i < 3 ; i++) {
        if(ui->tableWidget->item(i , 0) == NULL){
            state = false;
        }
    }
    if(state){
        on_pushButton_clicked();
    }
}
