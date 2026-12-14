#include "serialportip.h"
#include "ui_serialportip.h"
#include <QDir>
#include <QFile>
#include <QMessageBox>
#include <QTextStream>
#include <QDebug>


SerialPortIP::SerialPortIP(QWidget *parent) :
    QWidget(parent),
    ui(new Ui::SerialPortIP)
{
    ui->setupUi(this);

    QWidget::setWindowTitle("IP与端口号设置界面");

    ReadIp();
}

SerialPortIP::~SerialPortIP()
{
    delete ui;
}

void SerialPortIP::on_pushButton_clicked(){
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/机器IP参数.dat");
    if(file.open(QIODevice::ReadWrite) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);

    stream << ui->LE_IP->text();
    stream << ui->LE_IP_2->text();
    stream << ui->LE_IP_3->text();
    stream << ui->lineEdit->text();
    stream << ui->lineEdit_2->text();
    stream << ui->lineEdit_3->text();

    file.close();

    QList<QString> Ip = {ui->LE_IP->text(),ui->LE_IP_2->text(),ui->LE_IP_3->text()};
    QList<QString> Post = {ui->lineEdit->text(),ui->lineEdit_2->text(),ui->lineEdit_3->text()};

    emit sigTransferIp(Ip);
    emit sigTransferPost(Post);
    QMessageBox::information(NULL,"提示","保存成功");
}


void SerialPortIP::ReadIp(){
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/机器IP参数.dat");
    if(file.open(QIODevice::ReadOnly) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);
    QString i;
    stream >> i;
    ui->LE_IP->setText(i);
    stream >> i;
    ui->LE_IP_2->setText(i);
    stream >> i;
    ui->LE_IP_3->setText(i);

    stream >> i;
    ui->lineEdit->setText(i);
    stream >> i;
    ui->lineEdit_2->setText(i);
    stream >> i;
    ui->lineEdit_3->setText(i);


    file.close();
}

void SerialPortIP::GetIp(){
    QList<QString> Ip = {ui->LE_IP->text(),ui->LE_IP_2->text(),ui->LE_IP_3->text()};
    QList<QString> Post = {ui->lineEdit->text(),ui->lineEdit_2->text(),ui->lineEdit_3->text()};

    emit sigTransferIp(Ip);
    emit sigTransferPost(Post);

}

