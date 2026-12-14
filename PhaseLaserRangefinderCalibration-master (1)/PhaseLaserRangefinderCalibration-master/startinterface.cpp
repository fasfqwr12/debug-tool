#include "startinterface.h"
#include "ui_startinterface.h"
#include "mainwindow.h"
#include <QDir>
#include <QFile>
#include <QMessageBox>
#include <QDebug>
#include <QTextStream>
#include <QMessageBox>

StartInterface::StartInterface(QWidget *parent) :
    QWidget(parent),
    ui(new Ui::StartInterface)
{
    ui->setupUi(this);

    QWidget::setWindowTitle("设备信息设置界面");

    ui->LE_FStationName->setEnabled(0);
    ui->LE_FMachineCode->setEnabled(0);

    ReadData();
}

StartInterface::~StartInterface()
{
    delete ui;
}

void StartInterface::ReadData(){
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/设备信息参数.dat");
    if(file.open(QIODevice::ReadOnly) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);
    QString i;
    stream >> i;
    ui->LE_FStationName->setText(i);
    stream >> i;
    ui->LE_FMachineCode->setText(i);
    stream >> i;
    ui->LE_FCheckUser->setText(i);
}

void StartInterface::WriteData(){
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/设备信息参数.dat");
    if(file.open(QIODevice::ReadWrite) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);

    stream << ui->LE_FStationName->text();
    stream << ui->LE_FMachineCode->text();
    stream << ui->LE_FCheckUser->text();
}

void StartInterface::on_PB_OperationInterface_clicked()
{
    WriteData();
    p_MainWindow = new MainWindow();
    p_MainWindow->FStationName = ui->LE_FStationName->text();
    p_MainWindow->FMachineCode = ui->LE_FMachineCode->text();
    p_MainWindow->FCheckUser = ui->LE_FCheckUser->text();

    p_MainWindow->DeviceParameter();
    p_MainWindow->show();
    QWidget::close();
}

void StartInterface::on_PB_ObtainManagementPermissions_clicked()
{
    if(ui->LE_Password->text() == "147258369"){
        ui->LE_FStationName->setEnabled(1);
        ui->LE_FMachineCode->setEnabled(1);
    }
    else{
        QMessageBox::information(NULL,"提示","密码错误");
    }
}
