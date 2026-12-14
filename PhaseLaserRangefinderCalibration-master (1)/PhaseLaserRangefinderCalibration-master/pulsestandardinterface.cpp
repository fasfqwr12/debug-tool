#include "pulsestandardinterface.h"
#include "ui_pulsestandardinterface.h"
#include <QDir>
#include <QFile>
#include <QMessageBox>
#include <QDebug>
#include <QTextStream>


PulseStandardInterface::PulseStandardInterface(QWidget *parent) :
    QWidget(parent),
    ui(new Ui::PulseStandardInterface)
{
    ui->setupUi(this);

    QWidget::setWindowTitle("脉冲参数设置界面");

    ReadPulse();
}

PulseStandardInterface::~PulseStandardInterface()
{
    delete ui;
}

void PulseStandardInterface::on_PB_Save_clicked()
{
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/脉冲参数.dat");
    if(file.open(QIODevice::ReadWrite) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);

    stream << ui->SB_Single_CalibrationTarget_1->value();
    stream << ui->SB_Single_CalibrationTarget_2->value();
    stream << ui->SB_Single_TestTarget_1->value();
    stream << ui->SB_Single_TestTarget_2->value();
    stream << ui->SB_Single_TestTarget_3->value();
    stream << ui->SB_Double_CalibrationTarget_1->value();
    stream << ui->SB_Double_CalibrationTarget_2->value();
    stream << ui->SB_Double_TestTarget_1->value();
    stream << ui->SB_Double_TestTarget_2->value();
    stream << ui->SB_Double_TestTarget_3->value();
    stream << ui->SB_Mini_CalibrationTarget_1->value();
    stream << ui->SB_Mini_CalibrationTarget_2->value();
    stream << ui->SB_Mini_CalibrationTarget_3->value();
    stream << ui->SB_Mini_TestTarget_1->value();
    stream << ui->SB_Mini_TestTarget_2->value();

    stream << ui->SB_Single_CalibrationPulse_1->value();
    stream << ui->SB_Single_CalibrationPulse_2->value();
    stream << ui->SB_Single_TestPulse_1->value();
    stream << ui->SB_Single_TestPulse_2->value();
    stream << ui->SB_Single_TestPulse_3->value();
    stream << ui->SB_Double_CalibrationPulse_1->value();
    stream << ui->SB_Double_CalibrationPulse_2->value();
    stream << ui->SB_Double_TestPulse_1->value();
    stream << ui->SB_Double_TestPulse_2->value();
    stream << ui->SB_Double_TestPulse_3->value();
    stream << ui->SB_Mini_CalibrationPulse_1->value();
    stream << ui->SB_Mini_CalibrationPulse_2->value();
    stream << ui->SB_Mini_CalibrationPulse_3->value();
    stream << ui->SB_Mini_TestPulse_1->value();
    stream << ui->SB_Mini_TestPulse_2->value();

    stream << ui->SB_Single_TestErrorStandard_1->value();
    stream << ui->SB_Single_TestErrorStandard_2->value();
    stream << ui->SB_Single_TestErrorStandard_3->value();
    stream << ui->SB_Double_TestErrorStandard_1->value();
    stream << ui->SB_Double_TestErrorStandard_2->value();
    stream << ui->SB_Double_TestErrorStandard_3->value();
    stream << ui->SB_Mini_TestErrorStandard_1->value();
    stream << ui->SB_Mini_TestErrorStandard_2->value();

    stream << ui->SB_Single_CalibrationTimeout_1->value();
    stream << ui->SB_Single_CalibrationTimeout_2->value();
    stream << ui->SB_Single_TestTimeout_1->value();
    stream << ui->SB_Single_TestTimeout_2->value();
    stream << ui->SB_Single_TestTimeout_3->value();
    stream << ui->SB_Double_CalibrationTimeout_1->value();
    stream << ui->SB_Double_CalibrationTimeout_2->value();
    stream << ui->SB_Double_TestTimeout_1->value();
    stream << ui->SB_Double_TestTimeout_2->value();
    stream << ui->SB_Double_TestTimeout_3->value();
    stream << ui->SB_Mini_CalibrationTimeout_1->value();
    stream << ui->SB_Mini_CalibrationTimeout_2->value();
    stream << ui->SB_Mini_CalibrationTimeout_3->value();
    stream << ui->SB_Mini_TestTimeout_1->value();
    stream << ui->SB_Mini_TestTimeout_2->value();

    file.close();

    GetPulse();
    QMessageBox::information(NULL,"提示","保存成功");
}


void PulseStandardInterface::ReadPulse(){
    QString curPath = QDir::currentPath();
    QFile file(curPath + "/config/脉冲参数.dat");
    if(file.open(QIODevice::ReadOnly) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }
    QDataStream stream(&file);
    int i;

    stream >> i;
    ui->SB_Single_CalibrationTarget_1->setValue(i);
    stream >> i;
    ui->SB_Single_CalibrationTarget_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestTarget_1->setValue(i);
    stream >> i;
    ui->SB_Single_TestTarget_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestTarget_3->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationTarget_1->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationTarget_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestTarget_1->setValue(i);
    stream >> i;
    ui->SB_Double_TestTarget_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestTarget_3->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTarget_1->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTarget_2->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTarget_3->setValue(i);
    stream >> i;
    ui->SB_Mini_TestTarget_1->setValue(i);
    stream >> i;
    ui->SB_Mini_TestTarget_2->setValue(i);

    stream >> i;
    ui->SB_Single_CalibrationPulse_1->setValue(i);
    stream >> i;
    ui->SB_Single_CalibrationPulse_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestPulse_1->setValue(i);
    stream >> i;
    ui->SB_Single_TestPulse_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestPulse_3->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationPulse_1->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationPulse_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestPulse_1->setValue(i);
    stream >> i;
    ui->SB_Double_TestPulse_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestPulse_3->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationPulse_1->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationPulse_2->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationPulse_3->setValue(i);
    stream >> i;
    ui->SB_Mini_TestPulse_1->setValue(i);
    stream >> i;
    ui->SB_Mini_TestPulse_2->setValue(i);

    stream >> i;
    ui->SB_Single_TestErrorStandard_1->setValue(i);
    stream >> i;
    ui->SB_Single_TestErrorStandard_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestErrorStandard_3->setValue(i);
    stream >> i;
    ui->SB_Double_TestErrorStandard_1->setValue(i);
    stream >> i;
    ui->SB_Double_TestErrorStandard_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestErrorStandard_3->setValue(i);
    stream >> i;
    ui->SB_Mini_TestErrorStandard_1->setValue(i);
    stream >> i;
    ui->SB_Mini_TestErrorStandard_2->setValue(i);


    stream >> i;
    ui->SB_Single_CalibrationTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Single_CalibrationTimeout_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Single_TestTimeout_2->setValue(i);
    stream >> i;
    ui->SB_Single_TestTimeout_3->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Double_CalibrationTimeout_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Double_TestTimeout_2->setValue(i);
    stream >> i;
    ui->SB_Double_TestTimeout_3->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTimeout_2->setValue(i);
    stream >> i;
    ui->SB_Mini_CalibrationTimeout_3->setValue(i);
    stream >> i;
    ui->SB_Mini_TestTimeout_1->setValue(i);
    stream >> i;
    ui->SB_Mini_TestTimeout_2->setValue(i);

    file.close();
}


void PulseStandardInterface::GetPulse(){
    QList<int> SingleCalibrationLocationList = {ui->SB_Single_CalibrationTarget_1->value(),ui->SB_Single_CalibrationTarget_2->value()};
    QList<int> DoubleCalibrationLocationList = {ui->SB_Double_CalibrationTarget_1->value(),ui->SB_Double_CalibrationTarget_2->value()};
    QList<int> MiniCalibrationLocationList = {ui->SB_Mini_CalibrationTarget_1->value(),ui->SB_Mini_CalibrationTarget_2->value(),ui->SB_Mini_CalibrationTarget_3->value()};

    QList<int> SingleTestLocationList = {ui->SB_Single_TestTarget_1->value(),ui->SB_Single_TestTarget_2->value(),ui->SB_Single_TestTarget_3->value()};
    QList<int> DoubleTestLocationList = {ui->SB_Double_TestTarget_1->value(),ui->SB_Double_TestTarget_2->value(),ui->SB_Double_TestTarget_3->value()};
    QList<int> MiniTestLocationList = {ui->SB_Mini_TestTarget_1->value(),ui->SB_Mini_TestTarget_2->value()};

    QList<int> SingleCalibrationPulseList = {ui->SB_Single_CalibrationPulse_1->value(),ui->SB_Single_CalibrationPulse_2->value()};
    QList<int> DoubleCalibrationPulseList = {ui->SB_Double_CalibrationPulse_1->value(),ui->SB_Double_CalibrationPulse_2->value()};
    QList<int> MiniCalibrationPulseList = {ui->SB_Mini_CalibrationPulse_1->value(),ui->SB_Mini_CalibrationPulse_2->value(),ui->SB_Mini_CalibrationPulse_3->value()};

    QList<int> SingleTestPulseList = {ui->SB_Single_TestPulse_1->value(),ui->SB_Single_TestPulse_2->value(),ui->SB_Single_TestPulse_3->value()};
    QList<int> DoubleTestPulseList = {ui->SB_Double_TestPulse_1->value(),ui->SB_Double_TestPulse_2->value(),ui->SB_Double_TestPulse_3->value()};
    QList<int> MiniTestPulseList = {ui->SB_Mini_TestPulse_1->value(),ui->SB_Mini_TestPulse_2->value()};

    QList<int> SingleTestErrorStandardList = {ui->SB_Single_TestErrorStandard_1->value(),ui->SB_Single_TestErrorStandard_2->value(),ui->SB_Single_TestErrorStandard_3->value()};
    QList<int> DoubleTestErrorStandardList = {ui->SB_Double_TestErrorStandard_1->value(),ui->SB_Double_TestErrorStandard_2->value(),ui->SB_Double_TestErrorStandard_3->value()};
    QList<int> MiniTestErrorStandardList = {ui->SB_Mini_TestErrorStandard_1->value(),ui->SB_Mini_TestErrorStandard_2->value()};

    QList<int> SingleCalibrationTimeoutList = {ui->SB_Single_CalibrationTimeout_1->value()*1000,ui->SB_Single_CalibrationTimeout_2->value()*1000};
    QList<int> DoubleCalibrationTimeoutList = {ui->SB_Double_CalibrationTimeout_1->value()*1000,ui->SB_Double_CalibrationTimeout_2->value()*1000};
    QList<int> MiniCalibrationTimeoutList = {ui->SB_Mini_CalibrationTimeout_1->value()*1000,ui->SB_Mini_CalibrationTimeout_2->value()*1000,ui->SB_Mini_CalibrationTimeout_3->value()*1000};

    QList<int> SingleTestTimeoutList = {ui->SB_Single_TestTimeout_1->value()*1000,ui->SB_Single_TestTimeout_2->value()*1000,ui->SB_Single_TestTimeout_3->value()*1000};
    QList<int> DoubleTestTimeoutList = {ui->SB_Double_TestTimeout_1->value()*1000,ui->SB_Double_TestTimeout_2->value()*1000,ui->SB_Double_TestTimeout_3->value()*1000};
    QList<int> MiniTestTimeoutList = {ui->SB_Mini_TestTimeout_1->value()*1000,ui->SB_Mini_TestTimeout_2->value()*1000};

    QList<QList<int>> CalibrationLocatioList = {SingleCalibrationLocationList,DoubleCalibrationLocationList,MiniCalibrationLocationList};
    emit sigTransferCalibrationLocatioList(CalibrationLocatioList);

    QList<QList<int>> TestLocationList = {SingleTestLocationList,DoubleTestLocationList,MiniTestLocationList};
    emit sigTransferTestLocationList(TestLocationList);

    QList<QList<int>> CalibrationPulseList = {SingleCalibrationPulseList,DoubleCalibrationPulseList,MiniCalibrationPulseList};
    emit sigTransferCalibrationPulseList(CalibrationPulseList);

    QList<QList<int>> TestPulseList = {SingleTestPulseList,DoubleTestPulseList,MiniTestPulseList};
    emit sigTransferTestPulseList(TestPulseList);

    QList<QList<int>> ErrorStandardList = {SingleTestErrorStandardList,DoubleTestErrorStandardList,MiniTestErrorStandardList};
    emit sigTransferErrorStandardList(ErrorStandardList);

    QList<QList<int>> CalibrationTimeoutList = {SingleCalibrationTimeoutList,DoubleCalibrationTimeoutList,MiniCalibrationTimeoutList};
    emit sigTransferCalibrationTimeoutList(CalibrationTimeoutList);

    QList<QList<int>> TestTimeoutList = {SingleTestTimeoutList,DoubleTestTimeoutList,MiniTestTimeoutList};
    emit sigTransferTestTimeoutList(TestTimeoutList);
}

